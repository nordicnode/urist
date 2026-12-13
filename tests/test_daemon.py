"""Unit tests for the phase-4 daemon (config, token, drain offset,
HTTP auth + endpoints). No live game needed; the HTTP server is
exercised in-process with a fake client where required.
"""

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness import materials  # noqa: E402
from dfagent_harness import daemon as daemon_mod  # noqa: E402
from dfagent_harness.daemon import (  # noqa: E402
    Daemon,
    DaemonConfig,
    VG46_MAX_SPACE_RETRIES,
    _parse_autosave_request,
    _rss_mb,
    format_dialog_advance_failure,
    format_fort_ended_detail,
    load_config,
    load_or_create_token,
    save_config,
)
from dfagent_harness.dialogs import AdvanceStepError  # noqa: E402
from dfhack_rpc.errors import TransportError  # noqa: E402
from dfagent_harness.clock import absolute_tick  # noqa: E402
from dfagent_harness.events import EventBus, WatcherDrainer, make_event  # noqa: E402
from dfagent_harness.history import read_season_record  # noqa: E402
from dfagent_harness.planner import Decision  # noqa: E402
from dfagent_harness.server import create_server  # noqa: E402


def _shrub_field(shrubs):
    """probe_shrubs.lua compact field string for shrub dicts
    (flags 1=marked 2=brewable 4=edible 8=dead); a malformed
    dict becomes a malformed token, mirroring the old probe's
    malformed-entry shapes."""
    tokens = []
    for s in shrubs:
        pos = s.get("pos") if isinstance(s, dict) else None
        if (not isinstance(pos, list) or len(pos) != 3
                or not isinstance(s.get("marked"), bool)):
            tokens.append("junk")
            continue
        flags = ((1 if s["marked"] else 0)
                 + (2 if s.get("brewable") is True else 0)
                 + (4 if s.get("edible") is True else 0)
                 + (8 if s.get("dead") is True else 0))
        tokens.append(f"{pos[0]},{pos[1]},{pos[2]},{flags};")
    return "".join(tokens)


class ConfigTests(unittest.TestCase):
    def test_defaults_and_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            cfg = load_config(state_dir)
            self.assertEqual(cfg.http_port, 8765)
            self.assertEqual(cfg.df_port, 5000)
            cfg.http_port = 9999
            cfg.allow_raw_actions = True
            save_config(state_dir, cfg)
            reloaded = load_config(state_dir)
            self.assertEqual(reloaded.http_port, 9999)
            self.assertTrue(reloaded.allow_raw_actions)

    def test_malformed_config_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "config.json").write_text("{not json")
            self.assertEqual(load_config(state_dir).http_port, 8765)

    def test_unknown_keys_ignored(self):
        cfg = DaemonConfig.from_dict({"http_port": 1234, "nope": 1})
        self.assertEqual(cfg.http_port, 1234)

    def test_display_has_no_default(self):
        # A config that never mentions display must not resolve
        # to :99: the display is a property of the daemon
        # instance, and a scratch daemon guessing :99 would key
        # the live fort's game.
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp))
            self.assertIsNone(cfg.display)
            self.assertIsNone(DaemonConfig().display)

    def test_display_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            cfg = load_config(state_dir)
            cfg.display = ":97"
            save_config(state_dir, cfg)
            self.assertEqual(load_config(state_dir).display, ":97")

    def test_start_without_display_raises(self):
        # Fails loud before touching the journal, the DF, or the
        # planner loop.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(),
                            state_dir=Path(tmp))
            with self.assertRaisesRegex(ValueError, "no display"):
                daemon.start()

    def test_loop_paused_round_trip(self):
        # The loop state must survive a config save/load cycle, so a
        # daemon restart starts with the same loop state it stopped
        # with (2026-11-27: the reset to "running" fired an
        # immediate planner tick that unpaused DF and killed it).
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            cfg = load_config(state_dir)
            self.assertFalse(cfg.loop_paused)
            cfg.loop_paused = True
            save_config(state_dir, cfg)
            self.assertTrue(load_config(state_dir).loop_paused)

    def test_loop_paused_value_table(self):
        # VG-28 regression table: explicit true/false and a
        # missing key keep their meaning; every malformed value
        # fails closed (paused, strict bool) instead of passing
        # through — falsy shapes (null/0/[]) used to run the
        # loop, "false" used to pause it with a non-bool status.
        table = [
            ({"loop_paused": True}, True),
            ({"loop_paused": False}, False),
            ({}, False),
            ({"loop_paused": "true"}, True),
            ({"loop_paused": "false"}, True),
            ({"loop_paused": 1}, True),
            ({"loop_paused": 0}, True),
            ({"loop_paused": None}, True),
            ({"loop_paused": []}, True),
            ({"loop_paused": {}}, True),
            ({"loop_paused": ""}, True),
        ]
        for data, want in table:
            with self.subTest(data=data):
                with tempfile.TemporaryDirectory() as tmp:
                    state_dir = Path(tmp)
                    (state_dir / "config.json").write_text(
                        json.dumps(data))
                    cfg = load_config(state_dir)
                    self.assertIs(cfg.loop_paused, want)
                    # The startup save must not flip it either.
                    save_config(state_dir, cfg)
                    saved = json.loads(
                        (state_dir / "config.json").read_text())
                    self.assertIs(saved["loop_paused"], want)
                    self.assertIs(
                        load_config(state_dir).loop_paused, want)

    def test_unhonourable_config_fails_closed_paused(self):
        # VG-28: a config file that exists but cannot be
        # honoured must not reset loop_paused to the running
        # default — the old fallback returned plain defaults,
        # so "loop_paused": true beside one bad value became
        # False and the startup save wrote False over the file.
        raws = [
            "{not json",
            '{"loop_paused": true,}',
            '{"loop_paused": True}',
            "[1, 2]",
            '"just a string"',
            '{"loop_paused": true, "decider": "bogus"}',
            '{"loop_paused": false, "decider": "bogus"}',
            '{"loop_paused": true, "diary_writer": "bogus"}',
        ]
        for raw in raws:
            with self.subTest(raw=raw):
                with tempfile.TemporaryDirectory() as tmp:
                    state_dir = Path(tmp)
                    (state_dir / "config.json").write_text(raw)
                    cfg = load_config(state_dir)
                    self.assertIs(cfg.loop_paused, True)
                    # Other defaults still apply.
                    self.assertEqual(cfg.http_port, 8765)
                    save_config(state_dir, cfg)
                    saved = json.loads(
                        (state_dir / "config.json").read_text())
                    self.assertIs(saved["loop_paused"], True)

    def test_absent_config_is_fresh_defaults(self):
        # No file at all is a fresh daemon, not a malformed
        # one: loop_paused keeps the running default.
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIs(
                load_config(Path(tmp)).loop_paused, False)

    def test_save_config_atomic_no_leftovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            save_config(state_dir, DaemonConfig(loop_paused=True))
            self.assertEqual(
                [p.name for p in state_dir.iterdir()],
                ["config.json"])
            self.assertIs(
                load_config(state_dir).loop_paused, True)


class LoopPausedTests(unittest.TestCase):
    def _daemon(self, tmp, **cfg_kw):
        cfg = DaemonConfig(**cfg_kw)
        return Daemon(config=cfg, state_dir=Path(tmp))

    def test_daemon_init_reads_loop_paused_from_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(self._daemon(tmp)._loop_paused)
            self.assertTrue(
                self._daemon(tmp, loop_paused=True)._loop_paused)

    def test_set_loop_paused_persists_to_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            daemon = self._daemon(tmp)
            daemon.set_loop_paused(True)
            self.assertTrue(load_config(state_dir).loop_paused)
            daemon.set_loop_paused(False)
            self.assertFalse(load_config(state_dir).loop_paused)

    def test_restart_simulation_config_edit_survives(self):
        # VG-28 proof shape, offline: operator sets
        # loop_paused true in config.json while the daemon is
        # down; the next start (load + startup save + Daemon
        # construction) must come up paused with the file still
        # reading true. Explicit false likewise starts running,
        # and the pause/resume API still flips and persists.
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "config.json").write_text(json.dumps(
                {"loop_paused": True, "display": ":98"}))
            cfg = load_config(state_dir)
            save_config(state_dir, cfg)  # dfh startup save
            daemon = Daemon(config=load_config(state_dir),
                            state_dir=state_dir)
            self.assertIs(daemon._loop_paused, True)
            self.assertIs(json.loads(
                (state_dir / "config.json").read_text()
            )["loop_paused"], True)
            # Resume API unchanged: flips in memory + persists,
            # and a restart after it starts running.
            daemon.set_loop_paused(False)
            self.assertIs(daemon._loop_paused, False)
            restarted = Daemon(config=load_config(state_dir),
                               state_dir=state_dir)
            self.assertIs(restarted._loop_paused, False)
            restarted.set_loop_paused(True)
            self.assertIs(Daemon(
                config=load_config(state_dir),
                state_dir=state_dir)._loop_paused, True)

    def test_set_loop_paused_malformed_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            for bad in ("false", 0, None, []):
                with self.subTest(bad=bad):
                    daemon.set_loop_paused(bad)
                    self.assertIs(daemon._loop_paused, True)
                    self.assertIs(
                        load_config(Path(tmp)).loop_paused, True)

    def test_first_planner_tick_waits_one_interval(self):
        # A fresh daemon must not fire a planner tick (which
        # unpauses the game) before a controller has had a chance
        # to pause the loop. With a 0.2 s interval, no tick may fire
        # in the first 0.05 s, and at least one must fire by 0.8 s.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, planner_interval=0.2)
            calls = []
            daemon._pause_guard = lambda: None
            daemon._planner_tick = lambda: calls.append(1)
            thread = threading.Thread(target=daemon._planner_loop,
                                      daemon=True)
            thread.start()
            try:
                threading.Event().wait(0.05)
                self.assertEqual(calls, [])
                threading.Event().wait(0.75)
                self.assertGreaterEqual(len(calls), 1)
            finally:
                daemon._stop.set()
                thread.join(timeout=2.0)


class TokenTests(unittest.TestCase):
    def test_token_created_once_and_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            t1 = load_or_create_token(state_dir)
            t2 = load_or_create_token(state_dir)
            self.assertEqual(t1, t2)
            self.assertTrue(len(t1) >= 16)
            mode = (state_dir / "token").stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)

    def test_no_auth_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(
                load_or_create_token(Path(tmp), no_auth=True))

    def test_env_token_wins(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["DFH_AGENT_TOKEN"] = "env-token-123"
            try:
                self.assertEqual(
                    load_or_create_token(Path(tmp)), "env-token-123")
            finally:
                del os.environ["DFH_AGENT_TOKEN"]


class DrainOffsetTests(unittest.TestCase):
    def test_offset_persists_across_drainers(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "dfh-events.jsonl"
            log.write_text(
                '{"kind": "REPORT", "text": "a", "tick": 1, "year": 306}\n'
                '{"kind": "REPORT", "text": "b", "tick": 2, "year": 306}\n')
            offset_path = Path(tmp) / "drain-offset.json"
            d1 = WatcherDrainer(log, offset_path=offset_path)
            events = d1.drain()
            self.assertEqual(len(events), 2)
            self.assertGreater(d1.offset, 0)
            # A fresh drainer resumes instead of replaying.
            d2 = WatcherDrainer(log, offset_path=offset_path)
            self.assertEqual(d2.offset, d1.offset)
            self.assertEqual(d2.drain(), [])
            # New lines are picked up from the saved offset.
            with open(log, "a") as fh:
                fh.write('{"kind": "REPORT", "text": "c", "tick": 3, '
                         '"year": 306}\n')
            events2 = d2.drain()
            self.assertEqual(len(events2), 1)
            self.assertEqual(events2[0]["data"]["text"], "c")

    def test_read_saved_drain_offset(self):
        # The resume predicate the accounting seed keys off:
        # missing / corrupt / non-object is "no saved offset"
        # (full replay), a saved 0 is a resume (a previous drain
        # saw an empty log), a saved N is a resume.
        from dfagent_harness.events import read_saved_drain_offset
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            missing = tmp / "missing.json"
            self.assertIsNone(read_saved_drain_offset(missing))
            corrupt = tmp / "corrupt.json"
            corrupt.write_text("{not json", encoding="utf-8")
            self.assertIsNone(read_saved_drain_offset(corrupt))
            array = tmp / "array.json"
            array.write_text("[1, 2]", encoding="utf-8")
            self.assertIsNone(read_saved_drain_offset(array))
            wrong_type = tmp / "wrong.json"
            wrong_type.write_text('{"offset": "abc"}',
                                  encoding="utf-8")
            self.assertIsNone(read_saved_drain_offset(wrong_type))
            zero = tmp / "zero.json"
            zero.write_text('{"offset": 0}', encoding="utf-8")
            self.assertEqual(read_saved_drain_offset(zero), 0)
            numbered = tmp / "numbered.json"
            numbered.write_text('{"offset": 1234}', encoding="utf-8")
            self.assertEqual(read_saved_drain_offset(numbered), 1234)
            # A corrupt offset file still drains from 0, never
            # raises at construction.
            log = tmp / "dfh-events.jsonl"
            log.write_text(
                '{"kind": "REPORT", "text": "a", "tick": 1, '
                '"year": 306}\n')
            d = WatcherDrainer(log, offset_path=corrupt)
            self.assertEqual(d.offset, 0)
            self.assertEqual(len(d.drain()), 1)


class _FakeClient:
    def get_version(self):
        return {"dwarf_fortress_version": "0.47.05",
                "dfhack_version": "0.47.05-r8",
                "remote_fortress_reader_version": "0.21.0"}


def _serve(bus, **kw):
    server = create_server(bus, host="127.0.0.1", port=0, **kw)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def _get(port, path, token=None, headers=None):
    req_headers = dict(headers or {})
    if token:
        req_headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post(port, path, body, token=None):
    data = json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class ServerAuthTests(unittest.TestCase):
    def test_health_needs_no_token(self):
        bus = EventBus()
        server, port = _serve(bus, client=_FakeClient(), token="secret")
        try:
            status, body = _get(port, "/v1/health")
            self.assertEqual(status, 200)
            self.assertTrue(body["df_reachable"])
        finally:
            server.shutdown()
            server.server_close()

    def test_state_requires_token_when_set(self):
        bus = EventBus()
        server, port = _serve(bus, client=_FakeClient(), token="secret")
        try:
            status, body = _get(port, "/v1/state")
            self.assertEqual(status, 401)
            self.assertEqual(body["error"]["code"], "UNAUTHORIZED")
            status, body = _get(port, "/v1/state", token="wrong")
            self.assertEqual(status, 401)
        finally:
            server.shutdown()
            server.server_close()

    def test_no_token_configured_means_no_auth(self):
        bus = EventBus()
        server, port = _serve(bus, client=_FakeClient(), token=None)
        try:
            status, body = _get(port, "/v1/health")
            self.assertEqual(status, 200)
        finally:
            server.shutdown()
            server.server_close()

    def test_raw_actions_disabled_by_default(self):
        bus = EventBus()
        server, port = _serve(bus, client=_FakeClient(), token=None,
                              allow_raw_actions=False)
        try:
            status, body = _post(port, "/v1/actions/lua",
                                 {"code": "print(1)"})
            self.assertEqual(status, 403)
            status, body = _post(port, "/v1/actions/command",
                                 {"command": "ls"})
            self.assertEqual(status, 403)
        finally:
            server.shutdown()
            server.server_close()

    def test_unknown_action_is_bad_request(self):
        bus = EventBus()
        server, port = _serve(bus, client=_FakeClient(), token=None)
        try:
            status, body = _post(port, "/v1/actions/nope", {})
            self.assertEqual(status, 400)
        finally:
            server.shutdown()
            server.server_close()

    def test_unknown_endpoint_is_404(self):
        bus = EventBus()
        server, port = _serve(bus, client=_FakeClient(), token=None)
        try:
            status, body = _get(port, "/v1/nope")
            self.assertEqual(status, 404)
            self.assertEqual(body["error"]["code"], "NOT_FOUND")
        finally:
            server.shutdown()
            server.server_close()

    def test_tasks_listed(self):
        bus = EventBus()
        server, port = _serve(bus, client=_FakeClient(), token=None)
        try:
            status, body = _get(port, "/v1/tasks")
            self.assertEqual(status, 200)
            self.assertIn("brew", body["tasks"])
            self.assertIn("cook", body["tasks"])
            status, body = _get(port, "/v1/tasks/brew/plan")
            self.assertEqual(status, 200)
            self.assertTrue(body["steps"])
            status, body = _get(port, "/v1/tasks/nope/plan")
            self.assertEqual(status, 404)
        finally:
            server.shutdown()
            server.server_close()


class _SaveClient(_FakeClient):
    """Fake DFHack client for quicksave tests: run_lua answers the
    save-dir probe; the game itself is never touched."""

    def run_lua(self, code, timeout=None):
        if "cur_savegame" in code:
            return "region2"
        return ""

    def close(self):
        pass


class _RecordingSaveClient(_SaveClient):
    """_SaveClient that records every run_lua call, so a test
    can prove the autosave flag was never set."""

    def __init__(self):
        self.calls: list[str] = []

    def run_lua(self, code, timeout=None):
        self.calls.append(code)
        return super().run_lua(code, timeout)


class TestQuicksaveLocks(unittest.TestCase):
    """H3/H4 (2026-11-27, external review): the quicksave
    unpause window must hold daemon.lock (== the server's
    rpc_lock), and a failed save must not abort shutdown."""

    def _daemon(self, tmp):
        df_dir = tmp / "df"
        (df_dir / "data" / "save" / "region2").mkdir(parents=True)
        (df_dir / "data" / "save" / "region2" / "world.sav") \
            .write_bytes(b"x")
        # H9: /tmp is a 512M tmpfs, so the default 10 GiB
        # disk guard would trip these fixtures; the guard has
        # its own tests.
        daemon = Daemon(config=DaemonConfig(df_dir=str(df_dir), min_free_disk_bytes=0),
                        state_dir=tmp / "state")
        daemon.client = _SaveClient()
        return daemon, df_dir

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def test_quicksave_holds_lock_across_unpause_window(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir = self._daemon(tmp)
            entered = threading.Event()
            release = threading.Event()
            calls = []

            def fake_set_paused(client, paused):
                calls.append(paused)
                if paused is False:
                    entered.set()
                    release.wait(timeout=10)

            with mock.patch.object(daemon_mod, "set_paused",
                                   fake_set_paused):
                t = threading.Thread(
                    target=lambda: daemon._quicksave_if_due(force=True),
                    daemon=True)
                t.start()
                try:
                    self.assertTrue(entered.wait(timeout=10),
                                    "unpause never started")
                    # The saving thread holds daemon.lock across the
                    # window: another thread cannot take it.
                    self.assertFalse(daemon.lock.acquire(timeout=0.5))
                    # Drop a new backup dir in while the game is
                    # "running" so the first poll sees the save.
                    (df_dir / "data" / "save"
                     / "region2-00125-04-13").mkdir()
                    release.set()
                    t.join(timeout=15)
                    self.assertFalse(t.is_alive())
                finally:
                    release.set()
            self.assertEqual(calls, [False, True])
            self.assertTrue(daemon.lock.acquire(timeout=0.5))
            daemon.lock.release()

    def test_request_quicksave_is_async_and_deduped(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, _df_dir = self._daemon(tmp)
            entered = threading.Event()
            release = threading.Event()

            def fake(force=False):
                entered.set()
                release.wait(timeout=10)

            daemon._quicksave_if_due = fake
            first = daemon.request_quicksave()
            self.assertTrue(first["accepted"])
            self.assertFalse(first["already_running"])
            self.assertEqual(first["state"], "running")
            self.assertTrue(entered.wait(timeout=5))
            # The worker — not the HTTP request — holds the RPC
            # lock for the save (the old route held it in-request).
            acquired = daemon.lock.acquire(timeout=0.2)
            if acquired:
                daemon.lock.release()
            self.assertFalse(acquired)
            second = daemon.request_quicksave()
            self.assertTrue(second["already_running"])
            self.assertEqual(second["state"], "running")
            self.assertEqual(daemon.quicksave_status()["state"],
                             "running")
            release.set()
            worker = daemon._quicksave_worker
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            status = daemon.quicksave_status()
            self.assertEqual(status["state"], "done")
            self.assertIsNotNone(status["finished_at"])
            self.assertIsNone(status["error"])
            self._close(daemon)

    def test_request_quicksave_records_worker_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, _df_dir = self._daemon(tmp)

            def boom(force=False):
                raise RuntimeError("RPC down")

            daemon._quicksave_if_due = boom
            daemon.request_quicksave()
            daemon._quicksave_worker.join(timeout=5)
            self.assertFalse(daemon._quicksave_worker.is_alive())
            status = daemon.quicksave_status()
            self.assertEqual(status["state"], "error")
            self.assertIn("RPC down", status["error"])
            import sqlite3
            rows = list(sqlite3.connect(
                str(tmp / "state" / "journal.db")).execute(
                    "SELECT kind, detail FROM daemon_events "
                    "WHERE kind = 'daemon_error'"))
            self.assertTrue(any("async quicksave failed" in d
                                for _k, d in rows))
            self._close(daemon)

    def test_request_quicksave_records_start_failure(self):
        # A worker thread that never starts must not read as
        # "running" forever: the route 503s and the status is error.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, _df_dir = self._daemon(tmp)
            with mock.patch.object(threading.Thread, "start",
                                   side_effect=RuntimeError("no threads")):
                with self.assertRaises(RuntimeError):
                    daemon.request_quicksave()
            status = daemon.quicksave_status()
            self.assertEqual(status["state"], "error")
            self.assertIn("failed to start", status["error"])
            self.assertIsNotNone(status["finished_at"])
            self._close(daemon)

    def test_stop_survives_failed_quicksave(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, _df_dir = self._daemon(tmp)
            daemon.planner = object()  # stop() saves only with one
            stopped = []

            class _FakePoller:
                def stop(self, timeout=None):
                    stopped.append("poller")

            class _FakeServer:
                def shutdown(self):
                    stopped.append("shutdown")

                def server_close(self):
                    stopped.append("close")

            daemon.poller = _FakePoller()
            daemon.server = _FakeServer()

            def boom(client, paused):
                if paused is False:
                    raise RuntimeError("RPC down")

            with mock.patch.object(daemon_mod, "set_paused", boom):
                daemon.stop()  # must not raise
            self.assertEqual(stopped, ["poller", "shutdown", "close"])

    def test_quicksave_endpoint_returns_before_save_finishes(self):
        # Server half of H3, async shape (2026-12-05): the POST
        # must answer while the save still holds rpc_lock, and the
        # worker (not the request) holds the lock, so a concurrent
        # GET /v1/health answers busy without an RPC read.
        entered = threading.Event()
        release = threading.Event()
        lock = threading.RLock()

        class _BlockingDaemon:
            def _save(self):
                with lock:
                    entered.set()
                    release.wait(timeout=10)

            def request_quicksave(self):
                threading.Thread(target=self._save, daemon=True).start()
                return {"accepted": True, "state": "running",
                        "already_running": False}

        class _CountingClient(_FakeClient):
            def __init__(self):
                self.version_calls = 0

            def get_version(self):
                self.version_calls += 1
                return super().get_version()

        client = _CountingClient()
        server, port = _serve(EventBus(), client=client,
                              daemon=_BlockingDaemon(), token="<redacted>",
                              lock=lock)
        try:
            result = {}

            def post():
                result["post"] = _post(port, "/v1/control/quicksave",
                                      {}, token="<redacted>")

            t = threading.Thread(target=post, daemon=True)
            t.start()
            try:
                self.assertTrue(entered.wait(timeout=5),
                                "save never started")
                t.join(timeout=2)
                self.assertFalse(t.is_alive(),
                                 "the POST blocked on the save")
                self.assertEqual(result["post"][0], 200)
                self.assertTrue(result["post"][1]["accepted"])
                status, body = _get(port, "/v1/health",
                                    token="<redacted>")
                self.assertEqual(status, 200)
                self.assertTrue(body["busy"])
                self.assertEqual(client.version_calls, 0)
            finally:
                release.set()
            for _ in range(100):
                if lock.acquire(timeout=0.05):
                    lock.release()
                    break
            status, body = _get(port, "/v1/health", token="<redacted>")
            self.assertEqual(status, 200)
            self.assertTrue(body["df_reachable"])
            self.assertFalse(body["busy"])
            self.assertEqual(client.version_calls, 1)
        finally:
            release.set()
            server.shutdown()
            server.server_close()


class PostconditionTests(unittest.TestCase):
    """R2-2 wiring: Daemon._verify_task_postcondition verifies a
    completed task's claimed effect against a fresh paused state."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def test_verify_task_returns_verdict(self):
        from dfagent_harness.postcondition import Verdict
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = object()
            verdict = Verdict("pass", "brew completed: drink 2 -> 5")
            with mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    return_value={"stocks": {"drink_units": 5}}), \
                    mock.patch(
                        "dfagent_harness.postcondition.verify",
                        return_value=verdict) as mock_verify:
                got = daemon._verify_task_postcondition(
                    "task:brew", {"count": 1}, {"stocks": {}})
            self.assertIs(got, verdict)
            mock_verify.assert_called_once()
            self.assertEqual(mock_verify.call_args[0][0], "task:brew")
            daemon.journal.close()

    def test_verify_task_none_on_read_refused(self):
        from dfagent_harness.read_safety import ReadRefused
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = object()
            with mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=ReadRefused("cannot pause")):
                self.assertIsNone(
                    daemon._verify_task_postcondition(
                        "task:brew", {}, {"stocks": {}}))
            daemon.journal.close()


class SuspendedJobTests(unittest.TestCase):
    """R2-3 wiring: Daemon._diagnose_suspended_jobs journals a
    job_stuck event for each new or changed stuck-job diagnosis,
    and never ends the tick on a diagnosis failure. VG-35b: a
    suspended ConstructBuilding job journals under its own kind,
    ``construction_suspended``, and its ending journals as a
    clearance or an abort."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _state(self, tick=100000, jobs=None, buildings=None):
        state = {
            "status": {"year_tick": tick},
            "jobs": {"list": jobs if jobs is not None else [
                {"id": 1, "type": "ConstructBuilding",
                 "suspend": True, "pos": [95, 106, 175]}]},
        }
        if buildings is not None:
            state["buildings"] = {"list": buildings}
        return state

    def _workshop(self, bid=23, center=(95, 106, 175)):
        return {"id": bid, "type": "Workshop",
                "subtype": "Craftsdwarfs",
                "x1": 94, "y1": 105, "x2": 96, "y2": 107, "z": 175,
                "center": list(center)}

    def _events(self, daemon, kind):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def _job_stuck(self, daemon):
        return self._events(daemon, "job_stuck")

    def test_diagnose_journals_new_suspended_job(self):
        # A suspended ConstructBuilding job journals as the
        # VG-35b distinct kind, not as a generic job_stuck.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._diagnose_suspended_jobs(self._state())
            found = self._events(daemon, "construction_suspended")
            self.assertEqual(len(found), 1, found)
            self.assertIn("suspended", found[0]["detail"])
            self.assertIn("Construction job 1", found[0]["detail"])
            self.assertIn("[95, 106, 175]", found[0]["detail"])
            self.assertEqual(found[0]["tick"], 100000)
            self.assertEqual(self._job_stuck(daemon), [])
            daemon.journal.close()

    def test_construction_suspended_names_building(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._diagnose_suspended_jobs(self._state(
                buildings=[self._workshop()]))
            found = self._events(daemon, "construction_suspended")
            self.assertEqual(len(found), 1)
            self.assertIn("workshop building 23", found[0]["detail"])
            daemon.journal.close()

    def test_non_construction_suspended_still_job_stuck(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._diagnose_suspended_jobs(self._state(jobs=[
                {"id": 7, "type": "Dig", "suspend": True,
                 "pos": [95, 106, 175]}]))
            self.assertEqual(len(self._job_stuck(daemon)), 1)
            self.assertEqual(
                self._events(daemon, "construction_suspended"), [])
            daemon.journal.close()

    def test_ancient_orphan_gather_resumed_by_janitor(self):
        # suspended-job-churn live shape: GatherPlants #847 at
        # [179,158,55] suspend=true, age 217138 ticks, idle
        # HERBALIST Rakust #10164 — the daemon resumes it
        # deterministically and journals job_ancient_resumed;
        # no model decision is spent. An eat-map-owned job
        # (#872) is never touched (VG-35).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = object()
            daemon.planner = mock.Mock()
            daemon.planner.suspended_owned_job_ids.return_value = \
                {872}
            state = {
                "status": {"year": 1051, "year_tick": 141218,
                           "paused": True},
                "jobs": {"list": [
                    {"id": 847, "type": "GatherPlants",
                     "reaction": "", "pos": [179, 158, 55],
                     "suspend": True},
                    {"id": 872, "type": "GatherPlants",
                     "reaction": "", "pos": [174, 126, 55],
                     "suspend": True}]},
                "units": {"citizens": [
                    {"id": 10164, "name": "Rakust Alnistun",
                     "idle": True, "job": None,
                     "labors": ["HERBALIST"],
                     "pos": [98, 101, 55],
                     "stress": {"category": 3},
                     "mood": -1, "mood_name": "none"}]},
                "buildings": {"list": []},
                "stocks": {},
            }
            abs_tick = absolute_tick(1051, 141218)
            daemon.store.job_ages(abs_tick - 217138, [847, 872])
            ok = actions.ActionResult(
                ok=True, action="resume_job",
                reason="job #847 (GatherPlants) resumed")
            with mock.patch.object(daemon_mod, "act",
                                   return_value=ok) as act_mock, \
                    mock.patch.object(
                        Daemon, "_plant_target_viable",
                        return_value=True):
                daemon._janitor_ancient_suspended(state)
            act_mock.assert_called_once()
            self.assertEqual(act_mock.call_args.args[1],
                             "resume_job")
            self.assertEqual(act_mock.call_args.kwargs["job_id"],
                             847)
            found = self._events(daemon, "job_ancient_resumed")
            self.assertEqual(len(found), 1, found)
            self.assertIn("847", found[0]["detail"])
            daemon.journal.close()

    def test_diagnose_does_not_rejournal_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._diagnose_suspended_jobs(self._state())
            daemon._diagnose_suspended_jobs(self._state())
            self.assertEqual(
                len(self._events(daemon, "construction_suspended")),
                1)
            daemon.journal.close()

    def test_flag_clear_journals_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._diagnose_suspended_jobs(self._state())
            # The flag clears, the job still listed: cleared.
            cleared = self._state(
                tick=100100,
                jobs=[{"id": 1, "type": "ConstructBuilding",
                       "suspend": False, "pos": [95, 106, 175]}],
                buildings=[self._workshop()])
            daemon._diagnose_suspended_jobs(cleared)
            found = self._events(
                daemon, "construction_suspended_cleared")
            self.assertEqual(len(found), 1, found)
            self.assertIn("Construction job 1", found[0]["detail"])
            self.assertIn("suspension cleared", found[0]["detail"])
            self.assertEqual(found[0]["tick"], 100100)
            # Still one appearance row, and no abort.
            self.assertEqual(
                len(self._events(daemon, "construction_suspended")),
                1)
            self.assertEqual(
                self._events(daemon, "construction_suspended_aborted"),
                [])
            # A further tick with the flag still clear journals
            # nothing new.
            daemon._diagnose_suspended_jobs(
                self._state(tick=100200,
                            jobs=[{"id": 1,
                                   "type": "ConstructBuilding",
                                   "suspend": False,
                                   "pos": [95, 106, 175]}],
                            buildings=[self._workshop()]))
            self.assertEqual(len(self._events(
                daemon, "construction_suspended_cleared")), 1)
            daemon.journal.close()

    def test_cancel_journals_aborted(self):
        # VG-35b #5953 shape: the dwarf cancels the Construct
        # Building job — the bus job_cancelled text is the abort
        # signal, even though the workshop building still stands.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._diagnose_suspended_jobs(self._state(
                buildings=[self._workshop()]))
            gone = self._state(tick=100100, jobs=[],
                               buildings=[self._workshop()])
            cancel = make_event(
                "job_cancelled", "warning",
                {"text": "Logem cancels Construct Building",
                 "pos": [95, 106, 175], "announcement": True},
                tick=100100)
            daemon._diagnose_suspended_jobs(gone, [cancel])
            found = self._events(
                daemon, "construction_suspended_aborted")
            self.assertEqual(len(found), 1, found)
            self.assertIn("Logem cancels Construct Building",
                          found[0]["detail"])
            self.assertIn("NEW construction job",
                          found[0]["detail"])
            self.assertEqual(found[0]["tick"], 100100)
            self.assertEqual(self._events(
                daemon, "construction_suspended_cleared"), [])
            daemon.journal.close()

    def test_job_gone_building_stands_journals_cleared(self):
        # No cancel text, building still at the job's position:
        # the _wait_construction convention reads it as
        # completed, not cancelled.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._diagnose_suspended_jobs(self._state(
                buildings=[self._workshop()]))
            daemon._diagnose_suspended_jobs(self._state(
                tick=100100, jobs=[],
                buildings=[self._workshop()]))
            found = self._events(
                daemon, "construction_suspended_cleared")
            self.assertEqual(len(found), 1, found)
            self.assertIn("completed", found[0]["detail"])
            self.assertEqual(self._events(
                daemon, "construction_suspended_aborted"), [])
            daemon.journal.close()

    def test_job_gone_no_building_journals_aborted(self):
        # No cancel text and no building at the position: the
        # construction was cancelled or deconstructed.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._diagnose_suspended_jobs(self._state(
                buildings=[self._workshop()]))
            daemon._diagnose_suspended_jobs(self._state(
                tick=100100, jobs=[], buildings=[]))
            found = self._events(
                daemon, "construction_suspended_aborted")
            self.assertEqual(len(found), 1, found)
            self.assertIn("no building stands", found[0]["detail"])
            daemon.journal.close()

    def test_other_cancel_text_does_not_abort(self):
        # A cancel naming another job type must not abort this
        # construction's clearance: with the building standing
        # it reads as completed.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._diagnose_suspended_jobs(self._state(
                buildings=[self._workshop()]))
            gone = self._state(tick=100100, jobs=[],
                               buildings=[self._workshop()])
            other = make_event(
                "job_cancelled", "warning",
                {"text": "Logem cancels Construct Slab",
                 "pos": [95, 106, 175], "announcement": True},
                tick=100100)
            daemon._diagnose_suspended_jobs(gone, [other])
            self.assertEqual(self._events(
                daemon, "construction_suspended_aborted"), [])
            self.assertEqual(len(self._events(
                daemon, "construction_suspended_cleared")), 1)
            daemon.journal.close()

    def test_diagnose_failure_does_not_raise(self):
        # A state with no jobs section: observe() raises, and the
        # helper must swallow it (the tick continues).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._diagnose_suspended_jobs(
                {"status": {"year_tick": 100000}})
            self.assertEqual(self._job_stuck(daemon), [])
            daemon.journal.close()


class SuspendedConstructionReachableTests(unittest.TestCase):
    """VG-35b probe wiring: Daemon.
    _suspended_construction_reachable runs probe_site from a
    sane citizen to each game-suspended workshop's footprint and
    returns the job ids whose centre reads reachable — the
    resume gate for rule 1e3. VG-55: the origin is any sane
    citizen, not a construction-labor holder. Unknown state
    never resumes, and a probe failure never ends the tick."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(),
                        state_dir=Path(tmp))
        daemon.client = object()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _citizen(self, uid=5073, pos=(90, 100, 175),
                 labors=("CARPENTER",), mood_name="none"):
        return {"id": uid, "pos": list(pos), "labors": list(labors),
                "mood_name": mood_name}

    def _workshop(self, bid=23, center=(95, 106, 175),
                  x1=94, y1=105, x2=96, y2=107, z=175):
        return {"id": bid, "type": "Workshop",
                "subtype": "Craftsdwarfs",
                "x1": x1, "y1": y1, "x2": x2, "y2": y2, "z": z,
                "center": list(center)}

    def _state(self, tick=100000, citizens=None, jobs=None,
               buildings=None):
        return {
            "status": {"year_tick": tick},
            "units": {"citizens": citizens if citizens is not None
                      else [self._citizen()]},
            "jobs": {"list": jobs if jobs is not None else [
                {"id": 1, "type": "ConstructBuilding",
                 "suspend": True, "pos": [95, 106, 175]}]},
            "buildings": {"list": buildings if buildings is not None
                          else [self._workshop()]},
        }

    def test_no_probe_when_nothing_suspended(self):
        # No suspended construction: no Lua call at all (the
        # common case costs zero RPC), empty set.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(jobs=[
                {"id": 1, "type": "ConstructBuilding",
                 "suspend": False, "pos": [95, 106, 175]}])
            with mock.patch(
                    "dfagent_harness.actions._run_helper") as run:
                self.assertEqual(
                    daemon._suspended_construction_reachable(state),
                    set())
                run.assert_not_called()
            self._close(daemon)

    def test_reachable_job_returned_with_footprint_params(self):
        # The probe runs from a sane citizen to the workshop's
        # footprint rect (top-left + size), and a reachable
        # centre returns the job id.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "free": False,
                                  "reachable": True,
                                  "problems": ["building #23 "
                                               "overlaps site"]}
                    ) as run:
                found = daemon._suspended_construction_reachable(
                    self._state())
            self.assertEqual(found, {1})
            run.assert_called_once()
            args, _kwargs = run.call_args
            self.assertEqual(args[1], "probe_site.lua")
            self.assertEqual(args[2], {
                "x": 94, "y": 105, "z": 175,
                "width": 3, "height": 3,
                "from_x": 90, "from_y": 100, "from_z": 175})
            self._close(daemon)

    def test_unreachable_job_not_returned(self):
        # The probe says no path: the job stays out of the set
        # (a blind resume would change nothing).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "free": False,
                                  "reachable": False,
                                  "problems": ["no path from "
                                               "90,100,175 to site "
                                               "centre 95,106,175"]}):
                self.assertEqual(
                    daemon._suspended_construction_reachable(
                        self._state()),
                    set())
            self._close(daemon)

    def test_probe_failure_not_reachable_and_no_raise(self):
        # A transport failure on the probe reads as unknown,
        # never as reachable, and never ends the tick.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    side_effect=ValueError("bad json")):
                self.assertEqual(
                    daemon._suspended_construction_reachable(
                        self._state()),
                    set())
            self._close(daemon)

    def test_malformed_probe_result_not_reachable(self):
        # A helper-side failure (ok False, no reachable key)
        # and a non-dict probe result both read as unknown,
        # never as reachable, and never raise.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": False,
                                  "error": "boom"}):
                self.assertEqual(
                    daemon._suspended_construction_reachable(
                        self._state()),
                    set())
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value=["not-a-dict"]):
                self.assertEqual(
                    daemon._suspended_construction_reachable(
                        self._state()),
                    set())
            self._close(daemon)

    def test_no_client_no_probe(self):
        # No RPC client: no probe is attempted at all.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(),
                            state_dir=Path(tmp))
            with mock.patch(
                    "dfagent_harness.actions._run_helper") as run:
                self.assertEqual(
                    daemon._suspended_construction_reachable(
                        self._state()),
                    set())
                run.assert_not_called()
            self._close(daemon)

    def test_probe_runs_from_sane_citizen_without_labor(self):
        # VG-55: no construction labor is needed to work a
        # ConstructBuilding job, so a sane citizen who holds no
        # CARPENTER/MASON is still a probe origin — the probe
        # runs from his position and a reachable centre returns
        # the job id.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(citizens=[
                self._citizen(labors=("HERBALIST",))])
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "reachable": True}
                    ) as run:
                self.assertEqual(
                    daemon._suspended_construction_reachable(state),
                    {1})
                self.assertEqual(run.call_args[0][2]["from_x"], 90)
                self.assertEqual(run.call_args[0][2]["from_y"], 100)
            self._close(daemon)

    def test_no_sane_citizen_no_probe(self):
        # No sane citizen at all: there is no from-point, so
        # nothing is probed and nothing resumes.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(citizens=[])
            with mock.patch(
                    "dfagent_harness.actions._run_helper") as run:
                self.assertEqual(
                    daemon._suspended_construction_reachable(state),
                    set())
                run.assert_not_called()
            self._close(daemon)

    def test_insane_dwarf_is_not_the_from_point(self):
        # The only citizen is melancholy: he is not sane, so no
        # probe runs from his position.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(citizens=[
                self._citizen(mood_name="Melancholy")])
            with mock.patch(
                    "dfagent_harness.actions._run_helper") as run:
                self.assertEqual(
                    daemon._suspended_construction_reachable(state),
                    set())
                run.assert_not_called()
            self._close(daemon)

    def test_second_sane_citizen_used_when_first_has_no_pos(self):
        # The first sane citizen has a malformed pos: the probe
        # runs from the next sane citizen, not from nowhere.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            first = self._citizen(uid=1, pos=(90, 100, 175))
            first["pos"] = "not-a-pos"
            state = self._state(citizens=[
                first, self._citizen(uid=2, pos=(91, 101, 175))])
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "reachable": True}
                    ) as run:
                self.assertEqual(
                    daemon._suspended_construction_reachable(state),
                    {1})
                self.assertEqual(run.call_args[0][2]["from_x"], 91)
                self.assertEqual(run.call_args[0][2]["from_y"], 101)
            self._close(daemon)

    def test_malformed_footprint_skipped_without_probe(self):
        # The workshop record has no footprint: the job is
        # skipped (unknown), and no probe fires for it.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            workshop = self._workshop()
            del workshop["x1"]
            state = self._state(buildings=[workshop])
            with mock.patch(
                    "dfagent_harness.actions._run_helper") as run:
                self.assertEqual(
                    daemon._suspended_construction_reachable(state),
                    set())
                run.assert_not_called()
            self._close(daemon)

    def test_orphan_suspended_job_not_probed(self):
        # A suspended ConstructBuilding at no workshop center
        # is an orphan: suspended_workshop_constructions drops
        # it, so no probe runs.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(buildings=[])
            with mock.patch(
                    "dfagent_harness.actions._run_helper") as run:
                self.assertEqual(
                    daemon._suspended_construction_reachable(state),
                    set())
                run.assert_not_called()
            self._close(daemon)

    def test_one_bad_probe_does_not_block_the_other(self):
        # Two suspended constructions: a failing probe on the
        # first still lets the second return reachable.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            jobs = [
                {"id": 1, "type": "ConstructBuilding",
                 "suspend": True, "pos": [95, 106, 175]},
                {"id": 2, "type": "ConstructBuilding",
                 "suspend": True, "pos": [105, 106, 175]}]
            buildings = [self._workshop(),
                         self._workshop(bid=24,
                                        center=(105, 106, 175),
                                        x1=104, y1=105,
                                        x2=106, y2=107)]
            state = self._state(jobs=jobs, buildings=buildings)
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    side_effect=[ValueError("bad json"),
                                 {"ok": True, "reachable": True}]):
                self.assertEqual(
                    daemon._suspended_construction_reachable(state),
                    {2})
            self._close(daemon)

    def test_malformed_state_reads_as_empty(self):
        # A non-dict state never raises out of the gate: it
        # degrades to no resume this tick.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self.assertEqual(
                daemon._suspended_construction_reachable(None),
                set())
            self.assertEqual(
                daemon._suspended_construction_reachable("nope"),
                set())
            self._close(daemon)

    def _drive_tick(self, daemon, state, probe_result,
                    gather_box=None):
        """One full _planner_tick on dwarfmode/Default with the
        planner stubbed to capture its kwargs (mirrors
        MenuStallTests._drive_map_tick, with a state argument)."""
        import dfagent_harness.daemon as daemon_mod

        captured = {}

        class _FakePlanner:
            ticks = 3

            def tick(self, *args, **kwargs):
                captured.update(kwargs)
                return [{"ok": True}]

        daemon.planner = _FakePlanner()
        daemon.poller = mock.Mock()
        daemon._compute_trading = lambda state: {}
        daemon._record_snapshot = lambda state: None
        daemon._manager_present = lambda: True
        daemon._derive_sites = lambda state: []
        daemon._derive_dig_site = lambda state: None
        daemon._derive_gather_box = lambda state: gather_box
        daemon._diagnose_suspended_jobs = \
            lambda state, recent_events=None: None
        daemon._sweep_traps = lambda state: None
        daemon._check_goals = lambda state: None
        daemon._quicksave_if_due = lambda: None

        def fake_paused_read(client, fn, restore=False):
            return state

        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True,
                              "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.ui.fort_loaded",
                           return_value=True), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=fake_paused_read), \
                mock.patch.object(daemon_mod, "get_paused",
                                  return_value=False), \
                mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value=probe_result):
            daemon._planner_tick()
        return captured

    def test_planner_tick_receives_reachable_set(self):
        # End to end through _planner_tick: a suspended
        # construction whose probe reads reachable arrives at
        # planner.tick as suspended_reachable={job id}.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            captured = self._drive_tick(
                daemon, self._state(),
                {"ok": True, "reachable": True})
            self.assertEqual(captured.get("suspended_reachable"),
                             {1})
            self._close(daemon)

    def test_planner_tick_receives_empty_when_unreachable(self):
        # Same drive with an unreachable probe: the tick still
        # runs, with an empty reachable set (no resume fires).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            captured = self._drive_tick(
                daemon, self._state(),
                {"ok": True, "reachable": False})
            self.assertEqual(captured.get("suspended_reachable"),
                             set())
            self._close(daemon)

    def test_planner_tick_caches_derived_gather_box(self):
        # Gather-box guidance: one derivation serves both
        # consumers — the rule engine receives the derived box
        # (unchanged behaviour) and the daemon caches the same
        # value for the next tick's snapshot LOOP line.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            box = (171, 127, 65, 181, 137, 65)
            captured = self._drive_tick(
                daemon, self._state(),
                {"ok": True, "reachable": True},
                gather_box=box)
            self.assertEqual(captured.get("gather_box"), box)
            self.assertEqual(daemon._gather_box, box)
            self._close(daemon)

    def test_planner_tick_clears_cached_box_when_none_derived(self):
        # A None derivation overwrites the cache: once no
        # unmarked brewable shrubs remain, the LOOP line must
        # not keep suggesting the previous tick's box.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._drive_tick(
                daemon, self._state(),
                {"ok": True, "reachable": True},
                gather_box=(171, 127, 65, 181, 137, 65))
            self.assertEqual(daemon._gather_box,
                             (171, 127, 65, 181, 137, 65))
            captured = self._drive_tick(
                daemon, self._state(),
                {"ok": True, "reachable": True},
                gather_box=None)
            self.assertIsNone(captured.get("gather_box"))
            self.assertIsNone(daemon._gather_box)
            self._close(daemon)


class StuckJobReachabilityTests(unittest.TestCase):
    """stuck-brew-jobs probe wiring: Daemon.
    _stuck_job_reachability runs probe_site once per idle
    holder, from the holder's pos to the job's workshop
    footprint, stopping at the first success — the probe
    behind the diagnoser's not_taken verdict. A probe failure
    degrades to "not probed" (unknown), never a false no-path,
    never a dead tick. _diagnose_suspended_jobs journals a
    queue_wait diagnosis as job_queue_wait, never job_stuck.
    Live-grounded: still #25, brewers Ustuth 9322 / Aban 12520,
    brews 14106/14107 (2026-12-06)."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(),
                        state_dir=Path(tmp))
        daemon.client = object()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _brewer(self, uid=9322, name="Ustuth Olonrosat",
                idle=True, pos=(90, 100, 65)):
        return {"id": uid, "name": name, "idle": idle,
                "labors": ["BREWER"], "pos": list(pos),
                "stress": {"level": 0, "category": 3},
                "mood": -1, "mood_name": "none"}

    def _still(self, bid=25):
        return {"id": bid, "type": "Workshop", "subtype": "Still",
                "x1": 110, "y1": 94, "x2": 112, "y2": 96, "z": 65,
                "center": [111, 95, 65]}

    def _brew_job(self, job_id=14107):
        return {"id": job_id, "type": "CustomReaction",
                "reaction": "BREW_DRINK_FROM_PLANT",
                "pos": [111, 95, 65]}

    def _state(self, tick=100000, jobs=None, citizens=None,
               buildings=None):
        return {
            "status": {"year_tick": tick},
            "units": {"citizens": citizens if citizens is not None
                      else [self._brewer()]},
            "jobs": {"list": jobs if jobs is not None
                     else [self._brew_job()]},
            "buildings": {"list": buildings if buildings is not None
                          else [self._still()]},
            "stocks": {"brewable_stacks": 9,
                       "brewable_plants": 9, "empty_barrels": 36},
        }

    def _prime(self, daemon, state):
        # First sighting: probe_candidates records the
        # first-seen tick, so the age gate passes on the next
        # call at a later tick.
        daemon._suspended_jobs.probe_candidates(state)

    def _events(self, daemon, kind):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def test_no_probe_when_job_young(self):
        # First seen this tick: the age gate holds, no Lua call
        # at all (the common case costs zero RPC).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch(
                    "dfagent_harness.actions._run_helper") as run:
                self.assertEqual(
                    daemon._stuck_job_reachability(self._state()),
                    (set(), set()))
                run.assert_not_called()
            self._close(daemon)

    def test_reachable_job_returned_with_footprint_params(self):
        # The probe runs from the idle holder to the Still's
        # footprint rect (top-left + size), and a reachable
        # centre returns the job id.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._prime(daemon, self._state())
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "reachable": True}
                    ) as run:
                found = daemon._stuck_job_reachability(
                    self._state(tick=103000))
            self.assertEqual(found, ({14107}, set()))
            run.assert_called_once()
            args, _kwargs = run.call_args
            self.assertEqual(args[1], "probe_site.lua")
            self.assertEqual(args[2], {
                "x": 110, "y": 94, "z": 65,
                "width": 3, "height": 3,
                "from_x": 90, "from_y": 100, "from_z": 65})
            self._close(daemon)

    def test_unreachable_job_is_probed(self):
        # The probe says no path from the only idle holder: the
        # job lands in the probed set — the only jobs that may
        # receive the not_taken verdict.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._prime(daemon, self._state())
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "reachable": False}):
                self.assertEqual(
                    daemon._stuck_job_reachability(
                        self._state(tick=103000)),
                    (set(), {14107}))
            self._close(daemon)

    def test_probe_failure_not_probed_and_no_raise(self):
        # A transport failure on the probe reads as unknown,
        # never as probed, and never ends the tick.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._prime(daemon, self._state())
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    side_effect=ValueError("bad json")):
                self.assertEqual(
                    daemon._stuck_job_reachability(
                        self._state(tick=103000)),
                    (set(), set()))
            self._close(daemon)

    def test_first_success_stops(self):
        # Two idle holders: no path from the first, a path from
        # the second — the probe stops at the success, and the
        # job is reachable, not probed.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            citizens = [self._brewer(),
                        self._brewer(uid=12520,
                                     name="Aban Godensat",
                                     pos=(91, 101, 65))]
            self._prime(daemon, self._state(citizens=citizens))
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    side_effect=[{"ok": True, "reachable": False},
                                 {"ok": True, "reachable": True}]
                    ) as run:
                self.assertEqual(
                    daemon._stuck_job_reachability(
                        self._state(tick=103000,
                                    citizens=citizens)),
                    ({14107}, set()))
                self.assertEqual(run.call_count, 2)
                self.assertEqual(
                    run.call_args[0][2]["from_x"], 91)
                self.assertEqual(
                    run.call_args[0][2]["from_y"], 101)
            self._close(daemon)

    def test_no_client_no_probe(self):
        # No RPC client (a hand-built daemon): no probe runs,
        # and the job is in neither set.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = None
            self._prime(daemon, self._state())
            with mock.patch(
                    "dfagent_harness.actions._run_helper") as run:
                self.assertEqual(
                    daemon._stuck_job_reachability(
                        self._state(tick=103000)),
                    (set(), set()))
                run.assert_not_called()
            self._close(daemon)

    def test_one_by_one_fallback_when_no_building(self):
        # No building resolves at the job pos: the footprint
        # falls back to 1x1 at the job pos, and the probe still
        # runs against it.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            job = self._brew_job()
            job["pos"] = [50, 50, 65]
            state = self._state(buildings=[])
            state["jobs"]["list"] = [job]
            self._prime(daemon, state)
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "reachable": True}
                    ) as run:
                self.assertEqual(
                    daemon._stuck_job_reachability(
                        self._state(tick=103000, buildings=[],
                                    jobs=[job])),
                    ({14107}, set()))
                self.assertEqual(run.call_args[0][2], {
                    "x": 50, "y": 50, "z": 65,
                    "width": 1, "height": 1,
                    "from_x": 90, "from_y": 100, "from_z": 65})
            self._close(daemon)

    def test_malformed_state_reads_as_empty(self):
        # A non-dict state never raises out of the probe: it
        # degrades to no probe this tick.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self.assertEqual(
                daemon._stuck_job_reachability(None),
                (set(), set()))
            self.assertEqual(
                daemon._stuck_job_reachability("nope"),
                (set(), set()))
            self._close(daemon)

    def test_mixed_probe_failure_degrades_to_not_probed(self):
        # Two holders: the first probe fails, the second reads
        # no path. The job was NOT probed from every holder, so
        # it is in neither set — never a false no-path.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            citizens = [self._brewer(),
                        self._brewer(uid=12520,
                                     name="Aban Godensat",
                                     pos=(91, 101, 65))]
            self._prime(daemon, self._state(citizens=citizens))
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    side_effect=[ValueError("bad json"),
                                 {"ok": True, "reachable": False}]):
                self.assertEqual(
                    daemon._stuck_job_reachability(
                        self._state(tick=103000,
                                    citizens=citizens)),
                    (set(), set()))
            self._close(daemon)

    def test_queue_wait_journals_as_job_queue_wait(self):
        # The live shape (2026-12-06): brew 14107 unassigned
        # while sibling 14106 is being worked at still #25 by
        # Aban — the tail job journals as job_queue_wait, never
        # as job_stuck, and no probe is needed to say so.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = None
            aban = self._brewer(uid=12520, name="Aban Godensat",
                                idle=False, pos=[111, 95, 65])
            aban["job"] = {"type": "CustomReaction", "id": 14106,
                           "pos": [111, 95, 65]}
            citizens = [self._brewer(), aban]
            jobs = [self._brew_job(), self._brew_job(14106)]
            daemon._diagnose_suspended_jobs(
                self._state(citizens=citizens, jobs=jobs))
            daemon._diagnose_suspended_jobs(
                self._state(tick=103000, citizens=citizens,
                            jobs=jobs))
            found = self._events(daemon, "job_queue_wait")
            self.assertEqual(len(found), 1, found)
            self.assertIn("14107", found[0]["detail"])
            self.assertIn("14106", found[0]["detail"])
            self.assertIn("next in line", found[0]["detail"])
            self.assertEqual(self._events(daemon, "job_stuck"), [])
            self._close(daemon)

    def test_unprobed_idle_holder_journals_unknown_as_job_stuck(self):
        # No sibling in progress, an idle holder, and no probe
        # (no client): the job is unknown, not not_taken — and
        # it journals as job_stuck with the unprobed note.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = None
            daemon._diagnose_suspended_jobs(self._state())
            daemon._diagnose_suspended_jobs(
                self._state(tick=103000))
            found = self._events(daemon, "job_stuck")
            self.assertEqual(len(found), 1, found)
            self.assertIn("Pathing was not probed",
                          found[0]["detail"])
            self.assertEqual(
                self._events(daemon, "job_queue_wait"), [])
            self._close(daemon)

    def test_probed_unreachable_journals_true_not_taken(self):
        # The probe runs and reads no path from the only idle
        # holder: the job_stuck row is a TRUE not_taken, with
        # the probe behind it.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "reachable": False}):
                daemon._diagnose_suspended_jobs(self._state())
                daemon._diagnose_suspended_jobs(
                    self._state(tick=103000))
            found = self._events(daemon, "job_stuck")
            self.assertEqual(len(found), 1, found)
            self.assertIn("probed from every idle holder",
                          found[0]["detail"])
            self.assertEqual(
                self._events(daemon, "job_queue_wait"), [])
            self._close(daemon)


class ColdCacheGatherTests(unittest.TestCase):
    """Cold-cache warm-up (audit #8 finding 1): after a daemon
    restart the gather cache starts None, so tick 1's snapshot
    -- recorded before planner.tick runs -- had no Gather line
    and the model guessed a box (live decision 11: wrong z,
    picked-out). _planner_tick now derives once before the
    snapshot while the cache is cold, so tick 1 carries the
    line; later ticks keep the previous-tick convention, and
    the derivation still runs exactly once per tick (the
    warm-up IS the derivation, not an extra probe set)."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(),
                        state_dir=Path(tmp))
        daemon.client = object()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _state(self, tick=100000):
        return {
            "status": {"year_tick": tick},
            "units": {
                "citizens": [{"id": 5073, "pos": [90, 100, 175]}],
                "hostiles": [],
            },
            "jobs": {"list": []},
            "buildings": {"list": []},
        }

    def _drive_tick(self, daemon, state, box):
        """One full _planner_tick, capturing the gather box the
        snapshot saw (a stub _record_snapshot reading the cache
        at call time) and counting _derive_gather_box calls.
        Returns (seen, calls, planner_kwargs)."""
        import dfagent_harness.daemon as daemon_mod

        seen = {}
        calls = []
        captured = {}

        class _FakePlanner:
            ticks = 3

            def tick(self, *args, **kwargs):
                captured.update(kwargs)
                return [{"ok": True}]

        def _snapshot(state):
            seen["gather_box"] = daemon._gather_box
            return None

        def _derive(state):
            calls.append(1)
            return box

        daemon.planner = _FakePlanner()
        daemon.poller = mock.Mock()
        daemon._compute_trading = lambda state: {}
        daemon._record_snapshot = _snapshot
        daemon._manager_present = lambda: True
        daemon._derive_sites = lambda state: []
        daemon._derive_dig_site = lambda state: None
        daemon._derive_gather_box = _derive
        daemon._diagnose_suspended_jobs = \
            lambda state, recent_events=None: None
        daemon._sweep_traps = lambda state: None
        daemon._check_goals = lambda state: None
        daemon._quicksave_if_due = lambda: None

        def fake_paused_read(client, fn, restore=False):
            return state

        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True,
                              "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.ui.fort_loaded",
                           return_value=True), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=fake_paused_read), \
                mock.patch.object(daemon_mod, "get_paused",
                                  return_value=False), \
                mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "reachable": True}):
            daemon._planner_tick()
        return seen, calls, captured

    def test_cold_tick_snapshot_carries_derived_box(self):
        # A fresh daemon (cache None, as after a restart): the
        # snapshot recorded on tick 1 sees the derived box, the
        # rule engine gets the same box, and the derivation ran
        # exactly once -- the warm-up, not warm-up plus a
        # post-snapshot re-derivation.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            box = (171, 127, 65, 181, 137, 65)
            seen, calls, captured = self._drive_tick(
                daemon, self._state(), box)
            self.assertEqual(seen.get("gather_box"), box)
            self.assertEqual(captured.get("gather_box"), box)
            self.assertEqual(daemon._gather_box, box)
            self.assertEqual(len(calls), 1)
            self._close(daemon)

    def test_cold_tick_none_derivation_renders_no_box(self):
        # Fail-closed: a None derivation on a cold tick leaves
        # the snapshot with no box (no guessed box) and the
        # cache cold for the next tick; still one derivation.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            seen, calls, captured = self._drive_tick(
                daemon, self._state(), None)
            self.assertIsNone(seen.get("gather_box"))
            self.assertIsNone(captured.get("gather_box"))
            self.assertIsNone(daemon._gather_box)
            self.assertEqual(len(calls), 1)
            self._close(daemon)

    def test_warm_tick_snapshot_keeps_previous_box(self):
        # The previous-tick convention is unchanged: with a warm
        # cache the snapshot sees the previous tick's box while
        # the rule engine gets this tick's fresh one, and the
        # derivation still runs exactly once (post-snapshot).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            old = (171, 127, 65, 181, 137, 65)
            new = (100, 100, 65, 110, 110, 65)
            daemon._gather_box = old
            seen, calls, captured = self._drive_tick(
                daemon, self._state(), new)
            self.assertEqual(seen.get("gather_box"), old)
            self.assertEqual(captured.get("gather_box"), new)
            self.assertEqual(daemon._gather_box, new)
            self.assertEqual(len(calls), 1)
            self._close(daemon)

    def test_warm_tick_none_derivation_clears_cache(self):
        # A None derivation on a warm tick still overwrites the
        # cache (the snapshot keeps the one-tick lag and shows
        # the previous box); the tick still derives exactly once.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            old = (171, 127, 65, 181, 137, 65)
            daemon._gather_box = old
            seen, calls, captured = self._drive_tick(
                daemon, self._state(), None)
            self.assertEqual(seen.get("gather_box"), old)
            self.assertIsNone(captured.get("gather_box"))
            self.assertIsNone(daemon._gather_box)
            self.assertEqual(len(calls), 1)
            self._close(daemon)


class ColdCacheDigSiteTests(unittest.TestCase):
    """Cold-cache warm-up (audit #8 finding 1, dig-site
    follow-up): _dig_site has the same tick-1 hole Gather had
    -- the snapshot is recorded before planner.tick runs, so
    it read the previous tick's cached site and the cache
    starts None, and tick 1 rendered the fail-closed line.
    _planner_tick now derives once before the snapshot while
    the cache is cold, so tick 1 carries the Dig section;
    later ticks keep the previous-tick convention, and the
    derivation count is unchanged (the warm-up IS this tick's
    planner.tick derivation, not an extra one -- the
    _derive_sites call below also derives once per tick,
    before planner.tick, exactly as before; the driven tick
    here stubs _derive_sites, so the count asserts the
    warm-up plus the planner.tick argument collapse to one).
    The site fixture is live-observed: the cold-cache
    proof-before tick 393642 derived a down-stair at
    (7,87,50) with a 7x7 room one level below."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(),
                        state_dir=Path(tmp))
        daemon.client = object()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _state(self, tick=100000):
        return {
            "status": {"year_tick": tick},
            "units": {
                "citizens": [{"id": 5073, "pos": [90, 100, 175]}],
                "hostiles": [],
            },
            "jobs": {"list": []},
            "buildings": {"list": []},
        }

    def _site(self, stairs=(7, 87, 50)):
        return {"stairs": list(stairs),
                "room": [4, 84, 49, 10, 90, 49],
                "stage": "stairs",
                "reason": "down-stair at (7,87,50)",
                "surface_z": 50}

    def _drive_tick(self, daemon, state, site):
        """One full _planner_tick, capturing the dig site the
        snapshot saw (a stub _record_snapshot reading the cache
        at call time) and counting _derive_dig_site calls.
        Returns (seen, calls, planner_kwargs)."""
        import dfagent_harness.daemon as daemon_mod

        seen = {}
        calls = []
        captured = {}

        class _FakePlanner:
            ticks = 3

            def tick(self, *args, **kwargs):
                captured.update(kwargs)
                return [{"ok": True}]

        def _snapshot(state):
            seen["dig_site"] = daemon._dig_site
            return None

        def _derive(state):
            # The real _derive_dig_site sets self._dig_site on
            # every path (site or None); the stub honours that
            # contract so the cache assertions read the real
            # behaviour, not the stub's return alone.
            calls.append(1)
            daemon._dig_site = site
            return site

        daemon.planner = _FakePlanner()
        daemon.poller = mock.Mock()
        daemon._compute_trading = lambda state: {}
        daemon._record_snapshot = _snapshot
        daemon._manager_present = lambda: True
        daemon._derive_sites = lambda state: []
        daemon._derive_dig_site = _derive
        daemon._derive_gather_box = lambda state: (171, 127, 65,
                                                   181, 137, 65)
        daemon._diagnose_suspended_jobs = \
            lambda state, recent_events=None: None
        daemon._sweep_traps = lambda state: None
        daemon._check_goals = lambda state: None
        daemon._quicksave_if_due = lambda: None

        def fake_paused_read(client, fn, restore=False):
            return state

        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True,
                              "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.ui.fort_loaded",
                           return_value=True), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=fake_paused_read), \
                mock.patch.object(daemon_mod, "get_paused",
                                  return_value=False), \
                mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "reachable": True}):
            daemon._planner_tick()
        return seen, calls, captured

    def test_cold_tick_snapshot_carries_derived_site(self):
        # A fresh daemon (cache None, as after a restart): the
        # snapshot recorded on tick 1 sees the derived site, the
        # rule engine gets the same site, and the derivation ran
        # exactly once -- the warm-up, not warm-up plus a
        # post-snapshot re-derivation.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            site = self._site()
            seen, calls, captured = self._drive_tick(
                daemon, self._state(), site)
            self.assertEqual(seen.get("dig_site"), site)
            self.assertEqual(captured.get("dig_site"), site)
            self.assertEqual(daemon._dig_site, site)
            self.assertEqual(len(calls), 1)
            self._close(daemon)

    def test_cold_tick_none_derivation_renders_fail_closed(self):
        # Fail-closed: a None derivation on a cold tick leaves
        # the snapshot with no site (the Dig section renders
        # its "Do not propose a dig" line, never a guessed dig)
        # and the cache cold for the next tick; still one
        # derivation.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            seen, calls, captured = self._drive_tick(
                daemon, self._state(), None)
            self.assertIsNone(seen.get("dig_site"))
            self.assertIsNone(captured.get("dig_site"))
            self.assertIsNone(daemon._dig_site)
            self.assertEqual(len(calls), 1)
            self._close(daemon)

    def test_warm_tick_snapshot_keeps_previous_site(self):
        # The previous-tick convention is unchanged: with a warm
        # cache the snapshot sees the previous tick's site while
        # the rule engine gets this tick's fresh one, and the
        # derivation still runs exactly once (post-snapshot).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            old = self._site()
            new = self._site(stairs=(8, 88, 50))
            daemon._dig_site = old
            seen, calls, captured = self._drive_tick(
                daemon, self._state(), new)
            self.assertEqual(seen.get("dig_site"), old)
            self.assertEqual(captured.get("dig_site"), new)
            self.assertEqual(daemon._dig_site, new)
            self.assertEqual(len(calls), 1)
            self._close(daemon)

    def test_warm_tick_none_derivation_clears_cache(self):
        # A None derivation on a warm tick still overwrites the
        # cache (the snapshot keeps the one-tick lag and shows
        # the previous site); the tick still derives exactly once.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            old = self._site()
            daemon._dig_site = old
            seen, calls, captured = self._drive_tick(
                daemon, self._state(), None)
            self.assertEqual(seen.get("dig_site"), old)
            self.assertIsNone(captured.get("dig_site"))
            self.assertIsNone(daemon._dig_site)
            self.assertEqual(len(calls), 1)
            self._close(daemon)


class ThreatHoldTests(unittest.TestCase):
    """Threat hold (2026-12-02 S1 freeze): a hostile within 5
    tiles journals threat_hold and the tick stays paused through
    decide — but the hold NEVER skips decide or the end-of-tick
    unpause. The old early return froze the game for ~1h (66
    cycles at tick 336780, no decisions since 673) because a
    paused game never lets the hostile move away. Fixture
    numbers are live-observed: dist 3 (the frozen distance),
    tick 336780 (the frozen tick), dist 72 (where the hostile
    stood after the unpause burst)."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(),
                        state_dir=Path(tmp))
        daemon.client = object()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _state(self, tick=336780, citizens=None, hostiles=None):
        return {
            "status": {"year_tick": tick},
            "units": {
                "citizens": citizens if citizens is not None
                else [{"id": 5073, "pos": [90, 100, 54]}],
                "hostiles": hostiles if hostiles is not None
                else [],
            },
            "jobs": {"list": []},
            "buildings": {"list": []},
        }

    def _drive_tick(self, daemon, state, paused_start=True):
        """One full _planner_tick with a controllable pause
        flag. Returns (planner_called, set_paused_calls,
        paused_at_end)."""
        import dfagent_harness.daemon as daemon_mod

        called = {}
        paused = {"v": paused_start}
        set_calls = []

        class _FakePlanner:
            ticks = 3

            def tick(self, *args, **kwargs):
                called["ran"] = True
                return [{"ok": True}]

        daemon.planner = _FakePlanner()
        daemon.poller = mock.Mock()
        daemon._compute_trading = lambda state: {}
        daemon._record_snapshot = lambda state: None
        daemon._manager_present = lambda: True
        daemon._derive_sites = lambda state: []
        daemon._derive_dig_site = lambda state: None
        daemon._derive_gather_box = lambda state: None
        daemon._diagnose_suspended_jobs = \
            lambda state, recent_events=None: None
        daemon._sweep_traps = lambda state: None
        daemon._check_goals = lambda state: None
        daemon._quicksave_if_due = lambda: None

        def fake_paused_read(client, fn, restore=False):
            return state

        def fake_set_paused(client, value, send_space=True):
            set_calls.append((value, send_space))
            paused["v"] = value

        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True,
                              "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.ui.fort_loaded",
                           return_value=True), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=fake_paused_read), \
                mock.patch.object(daemon_mod, "get_paused",
                                  side_effect=lambda c: paused["v"]), \
                mock.patch.object(daemon_mod, "set_paused",
                                  side_effect=fake_set_paused), \
                mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "reachable": False}):
            daemon._planner_tick()
        return called, set_calls, paused["v"]

    def _holds(self, daemon):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == "threat_hold"]

    def test_held_tick_still_decides(self):
        # Hostile 3 tiles from a citizen (the live frozen
        # distance): the tick journals threat_hold AND decides.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            called, _, _ = self._drive_tick(
                daemon, self._state(
                    hostiles=[{"pos": [93, 100, 54]}]))
            self.assertTrue(called.get("ran"))
            holds = self._holds(daemon)
            self.assertEqual(len(holds), 1, holds)
            self.assertIn("3 tiles", holds[0]["detail"])
            self.assertIn("hold 1 in a row", holds[0]["detail"])
            self.assertEqual(holds[0]["tick"], 336780)
            self._close(daemon)

    def test_held_tick_unpauses_at_end(self):
        # The held tick ends unpaused like any other tick:
        # the game advances between holds instead of freezing.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            _, set_calls, paused_end = self._drive_tick(
                daemon, self._state(
                    hostiles=[{"pos": [93, 100, 54]}]),
                paused_start=True)
            self.assertIn((False, False), set_calls, set_calls)
            self.assertFalse(paused_end)
            self._close(daemon)

    def test_hold_journals_every_held_tick_and_streak_resets(self):
        # The hold stays visible while the threat persists
        # (one event per held tick, streak counting the
        # episode), and a clear tick resets the streak.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            near = self._state(hostiles=[{"pos": [93, 100, 54]}])
            far = self._state(hostiles=[{"pos": [162, 100, 54]}])
            self._drive_tick(daemon, near)
            self._drive_tick(daemon, near)
            holds = self._holds(daemon)
            self.assertEqual(len(holds), 2, holds)
            self.assertIn("hold 1 in a row", holds[1]["detail"])
            self.assertIn("hold 2 in a row", holds[0]["detail"])
            self.assertEqual(daemon._threat_hold_streak, 2)
            called, _, _ = self._drive_tick(daemon, far)
            self.assertTrue(called.get("ran"))
            self.assertEqual(len(self._holds(daemon)), 2)
            self.assertEqual(daemon._threat_hold_streak, 0)
            self._close(daemon)

    def test_no_hold_when_hostile_far(self):
        # Hostile 72 tiles away (where the live hostile stood
        # after the unpause burst): decide runs, no hold.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            called, _, _ = self._drive_tick(
                daemon, self._state(
                    hostiles=[{"pos": [162, 100, 54]}]))
            self.assertTrue(called.get("ran"))
            self.assertEqual(self._holds(daemon), [])
            self.assertEqual(daemon._threat_hold_streak, 0)
            self._close(daemon)

    def test_no_hold_without_hostiles(self):
        # No hostiles at all: decide runs, no hold, streak 0.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            called, _, _ = self._drive_tick(daemon, self._state())
            self.assertTrue(called.get("ran"))
            self.assertEqual(self._holds(daemon), [])
            self.assertEqual(daemon._threat_hold_streak, 0)
            self._close(daemon)

    def test_malformed_entries_skipped_not_fatal(self):
        # Malformed hostile/citizen entries in the collect never
        # raise out of the hold read: the well-formed pair still
        # yields dist 3 and the tick decides. When every entry
        # is malformed the distance is unknown (no hold) and the
        # tick still decides.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            mixed = self._state(
                citizens=[None, {"pos": "x"},
                          {"id": 5073, "pos": [90, 100, 54]}],
                hostiles=["nope", {"pos": [1, 2]},
                          {"pos": [93, 100, 54]}])
            called, _, _ = self._drive_tick(daemon, mixed)
            self.assertTrue(called.get("ran"))
            self.assertEqual(len(self._holds(daemon)), 1)
            broken = self._state(
                citizens=["nope"],
                hostiles=[{"pos": [1, 2, 3, 4]}])
            called, _, _ = self._drive_tick(daemon, broken)
            self.assertTrue(called.get("ran"))
            self.assertEqual(len(self._holds(daemon)), 1)
            self.assertEqual(daemon._threat_hold_streak, 0)
            # A non-list hostiles section reads as unknown (no
            # hold), never a raise out of the tick.
            called, _, _ = self._drive_tick(
                daemon, self._state(hostiles=5))
            self.assertTrue(called.get("ran"))
            self.assertEqual(len(self._holds(daemon)), 1)
            self._close(daemon)


class PostTickSampleTests(unittest.TestCase):
    """Post-tick detector sample (PrepareMeal job 540, S3
    2026-12-03): a tick's action can create a job that completes
    before the next tick's collect, so the detector — which only
    ever sees the poller's collects — never sees it, and M7
    accounting counts it nowhere. _planner_tick takes one poller
    pass after the tick's actions, while the game is still paused
    and before the end-of-tick unpause, so the post-action world
    becomes a detector sample."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(),
                        state_dir=Path(tmp))
        daemon.client = object()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _state(self):
        return {
            "status": {"year_tick": 59496},
            "units": {"citizens": [{"id": 5073, "pos": [90, 100, 54]}],
                      "hostiles": []},
            "jobs": {"list": []},
            "buildings": {"list": []},
        }

    def _drive_tick(self, daemon, state, records, poller):
        """One full _planner_tick with a fake planner returning
        ``records`` and a recording poller. Returns
        (set_paused_calls, paused_at_end)."""
        import dfagent_harness.daemon as daemon_mod

        paused = {"v": True}
        set_calls = []

        class _FakePlanner:
            ticks = 3

            def tick(self, *args, **kwargs):
                return records

        daemon.planner = _FakePlanner()
        daemon.poller = poller
        daemon._compute_trading = lambda state: {}
        daemon._record_snapshot = lambda state: None
        daemon._manager_present = lambda: True
        daemon._derive_sites = lambda state: []
        daemon._derive_dig_site = lambda state: None
        daemon._derive_gather_box = lambda state: None
        daemon._diagnose_suspended_jobs = \
            lambda state, recent_events=None: None
        daemon._sweep_traps = lambda state: None
        daemon._check_goals = lambda state: None
        daemon._quicksave_if_due = lambda: None

        def fake_paused_read(client, fn, restore=False):
            return state

        def fake_set_paused(client, value, send_space=True):
            set_calls.append((value, send_space))
            paused["v"] = value

        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True,
                              "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.ui.fort_loaded",
                           return_value=True), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=fake_paused_read), \
                mock.patch.object(daemon_mod, "get_paused",
                                  side_effect=lambda c: paused["v"]), \
                mock.patch.object(daemon_mod, "set_paused",
                                  side_effect=fake_set_paused), \
                mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "reachable": False}):
            daemon._planner_tick()
        return set_calls, paused["v"]

    class _RecordingPoller:
        def __init__(self, fail=False):
            self.calls = 0
            self.fail = fail

        def poll_once(self, force=False):
            self.calls += 1
            if self.fail:
                raise RuntimeError("poller boom")
            return []

    def test_samples_after_action_tick(self):
        # An executed action means the world may have changed
        # (bursts advanced the game, jobs were created): one
        # post-tick poller pass, before the unpause.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            poller = self._RecordingPoller()
            self._drive_tick(
                daemon, self._state(),
                [{"ok": True, "status": "executed"}], poller)
            self.assertEqual(poller.calls, 1)
            self._close(daemon)

    def test_failed_action_still_samples(self):
        # Decision 22's shape: the queue_job action failed its
        # postcondition, but it HAD created job 540 — the sample
        # must run for failed actions too, not just ok ones.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            poller = self._RecordingPoller()
            self._drive_tick(
                daemon, self._state(),
                [{"ok": False, "status": "failed"}], poller)
            self.assertEqual(poller.calls, 1)
            self._close(daemon)

    def test_no_sample_when_nothing_attempted(self):
        # Deferred/blocked rows have ok None and ran nothing, so
        # the world cannot have changed: no extra collect.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            poller = self._RecordingPoller()
            self._drive_tick(
                daemon, self._state(),
                [{"ok": None, "status": "deferred"}], poller)
            self.assertEqual(poller.calls, 0)
            self._close(daemon)

    def test_no_sample_when_no_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            poller = self._RecordingPoller()
            self._drive_tick(daemon, self._state(), [], poller)
            self.assertEqual(poller.calls, 0)
            self._close(daemon)

    def test_sample_failure_never_kills_tick(self):
        # A failing poller pass must not kill the tick or block
        # the end-of-tick unpause.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            poller = self._RecordingPoller(fail=True)
            set_calls, paused_end = self._drive_tick(
                daemon, self._state(),
                [{"ok": True, "status": "executed"}], poller)
            self.assertEqual(poller.calls, 1)
            self.assertIn((False, False), set_calls, set_calls)
            self.assertFalse(paused_end)
            self._close(daemon)

    def test_no_poller_is_a_noop(self):
        # Directly: _post_tick_sample with no poller returns
        # quietly. (Through _planner_tick this is unreachable —
        # a tick with no poller is skipped before decide — but
        # the helper must not assume one exists.)
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.poller = None
            daemon._post_tick_sample(
                [{"ok": True, "status": "executed"}])
            self._close(daemon)


class TrapSweepTests(unittest.TestCase):
    """R2-13 wiring: Daemon._sweep_traps journals a trap_attention
    event for each new or changed needs_attention diagnosis, never
    journals "unknown" (the read-back gap), and never ends the tick
    on a sweep failure."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _state(self, tick=100000, traps=None):
        return {
            "status": {"year_tick": tick},
            "units": {"hostiles": [], "citizens": []},
            "buildings": {"list": traps if traps is not None else []},
        }

    def _jammed(self, tid=8):
        return {"id": tid, "type": "Trap", "trap_type": "WeaponTrap",
                "loaded": True, "jammed": True, "contents": [],
                "prisoner": None, "center": [95, 106, 175]}

    def _attention(self, daemon):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == "trap_attention"]

    def test_sweep_journals_jammed_trap_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._sweep_traps(self._state(traps=[self._jammed()]))
            found = self._attention(daemon)
            self.assertEqual(len(found), 1, found)
            self.assertIn("stuck", found[0]["detail"])
            self.assertEqual(found[0]["tick"], 100000)
            # A second sweep with the same status does not re-journal.
            daemon._sweep_traps(self._state(traps=[self._jammed()]))
            self.assertEqual(len(self._attention(daemon)), 1)
            daemon.journal.close()

    def test_sweep_never_journals_unknown(self):
        # A plain buildings-list record (no trap_type yet — the
        # read-back has not landed) diagnoses "unknown", which is
        # the read-back gap, not a trap problem: nothing is
        # journaled.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._sweep_traps(self._state(traps=[
                {"id": 8, "type": "Trap",
                 "center": [95, 106, 175]}]))
            self.assertEqual(self._attention(daemon), [])
            daemon.journal.close()

    def test_sweep_rejournals_after_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._sweep_traps(self._state(traps=[self._jammed()]))
            self.assertEqual(len(self._attention(daemon)), 1)
            # The trap clears (armed) — the entry drops.
            armed = self._jammed()
            armed["jammed"] = False
            daemon._sweep_traps(self._state(traps=[armed]))
            self.assertEqual(len(self._attention(daemon)), 1)
            # It jams again — journaled again.
            daemon._sweep_traps(self._state(traps=[self._jammed()]))
            self.assertEqual(len(self._attention(daemon)), 2)
            daemon.journal.close()

    def test_sweep_failure_does_not_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._sweep_traps({"status": {"year_tick": 100000}})
            self.assertEqual(self._attention(daemon), [])
            daemon.journal.close()


class WatcherContinuityTests(unittest.TestCase):
    """R2-4 wiring: Daemon._on_continuity_report reinstalls the
    watcher and journals the outcome."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _events(self, daemon, kind):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def _report(self, **over):
        report = {"status": "ok", "kind": None, "detail": "ok",
                  "needs_reinstall": False, "events_new": 1,
                  "duplicates_dropped": 0}
        report.update(over)
        return report

    def test_reinstall_on_needs_reinstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            daemon.watch_log = Path(tmp) / "dfh-events.jsonl"
            with mock.patch(
                    "dfagent_harness.daemon.install_watcher") as inst:
                daemon._on_continuity_report(self._report(
                    status="gap", kind="watcher_stalled",
                    detail="no records for 30 polls",
                    needs_reinstall=True, events_new=0))
            inst.assert_called_once_with(daemon.client,
                                         daemon.watch_log)
            reinstalled = self._events(daemon, "watcher_reinstalled")
            self.assertEqual(len(reinstalled), 1)
            self.assertIn("watcher_stalled", reinstalled[0]["detail"])
            daemon.journal.close()

    def test_gap_on_log_truncated(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            daemon._on_continuity_report(self._report(
                status="gap", kind="log_truncated",
                detail="log rotated", events_new=0,
                duplicates_dropped=2))
            gap = self._events(daemon, "watcher_gap")
            self.assertEqual(len(gap), 1)
            self.assertEqual(
                self._events(daemon, "watcher_reinstalled"), [])
            daemon.journal.close()

    def test_ok_report_does_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            daemon._on_continuity_report(self._report())
            watcher_kinds = [e["kind"] for e in
                             daemon.journal.recent_events()
                             if e["kind"].startswith("watcher")]
            self.assertEqual(watcher_kinds, [])
            daemon.journal.close()

    def test_failed_reinstall_is_journaled(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            daemon.watch_log = Path(tmp) / "dfh-events.jsonl"
            with mock.patch(
                    "dfagent_harness.daemon.install_watcher",
                    side_effect=RuntimeError("no game")):
                daemon._on_continuity_report(self._report(
                    status="gap", kind="watcher_stalled",
                    detail="stalled", needs_reinstall=True,
                    events_new=0))
            failed = self._events(daemon, "watcher_reinstall_failed")
            self.assertEqual(len(failed), 1)
            self.assertEqual(
                self._events(daemon, "watcher_reinstalled"), [])
            daemon.journal.close()

    def test_stall_with_watcher_installed_skips_reinstall(self):
        # VG-48: a stall verdict can mean a quiet fort, not a dead
        # watcher — the daemon verifies against the game first and
        # skips the reinstall when the watcher is still installed.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            daemon.watch_log = Path(tmp) / "dfh-events.jsonl"
            with mock.patch(
                    "dfagent_harness.daemon.install_watcher") as inst:
                with mock.patch(
                        "dfagent_harness.daemon.watcher_status",
                        return_value={"ok": True, "installed": True,
                                      "on_state_change": True}):
                    daemon._on_continuity_report(self._report(
                        status="gap", kind="watcher_stalled",
                        detail="no records for 30 polls",
                        needs_reinstall=True, events_new=0))
            inst.assert_not_called()
            self.assertEqual(
                self._events(daemon, "watcher_reinstalled"), [])
            gap = self._events(daemon, "watcher_gap")
            self.assertEqual(len(gap), 1)
            self.assertIn("quiet fort", gap[0]["detail"])
            daemon.journal.close()

    def test_stall_with_watcher_gone_reinstalls(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            daemon.watch_log = Path(tmp) / "dfh-events.jsonl"
            with mock.patch(
                    "dfagent_harness.daemon.install_watcher") as inst:
                with mock.patch(
                        "dfagent_harness.daemon.watcher_status",
                        return_value={"ok": True, "installed": False,
                                      "on_state_change": False}):
                    daemon._on_continuity_report(self._report(
                        status="gap", kind="watcher_stalled",
                        detail="no records for 30 polls",
                        needs_reinstall=True, events_new=0))
            inst.assert_called_once_with(daemon.client,
                                         daemon.watch_log)
            self.assertEqual(
                len(self._events(daemon, "watcher_reinstalled")), 1)
            daemon.journal.close()

    def test_regression_with_hook_reinstalled_skips_daemon_reinstall(self):
        # A genuine reload: the in-game onStateChange hook already
        # reinstalled the watcher, so the daemon must not reinstall
        # again — it journals the hook's work instead.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            daemon.watch_log = Path(tmp) / "dfh-events.jsonl"
            with mock.patch(
                    "dfagent_harness.daemon.install_watcher") as inst:
                with mock.patch(
                        "dfagent_harness.daemon.watcher_status",
                        return_value={"ok": True, "installed": True,
                                      "on_state_change": True}):
                    daemon._on_continuity_report(self._report(
                        status="gap", kind="tick_regression",
                        detail="game tick regressed",
                        needs_reinstall=True, events_new=2))
            inst.assert_not_called()
            gap = self._events(daemon, "watcher_gap")
            self.assertEqual(len(gap), 1)
            self.assertIn("reload hook", gap[0]["detail"])
            daemon.journal.close()

    def test_verify_failure_fails_safe_to_reinstall(self):
        # The probe itself failed: reinstall anyway (the old
        # behaviour) and say the probe failed.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            daemon.watch_log = Path(tmp) / "dfh-events.jsonl"
            with mock.patch(
                    "dfagent_harness.daemon.install_watcher") as inst:
                with mock.patch(
                        "dfagent_harness.daemon.watcher_status",
                        side_effect=RuntimeError("no game")):
                    daemon._on_continuity_report(self._report(
                        status="gap", kind="watcher_stalled",
                        detail="stalled", needs_reinstall=True,
                        events_new=0))
            inst.assert_called_once_with(daemon.client,
                                         daemon.watch_log)
            self.assertEqual(
                len(self._events(daemon, "watcher_verify_failed")), 1)
            self.assertEqual(
                len(self._events(daemon, "watcher_reinstalled")), 1)
            daemon.journal.close()


class TradeScreenTests(unittest.TestCase):
    """R2-5 wiring: Daemon._at_depot_caravan reads the at-depot
    caravan from the poller's last collect."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def test_at_depot_caravan_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.poller = mock.Mock()
            daemon.poller.last_state = {
                "caravans": {"list": [
                    {"id": 1, "race": "Human",
                     "state": "approaching"},
                    {"id": 2, "race": "Elven",
                     "state": "at_depot"}]}}
            car = daemon._at_depot_caravan()
            self.assertIsNotNone(car)
            self.assertEqual(car["id"], 2)
            self.assertEqual(car["race"], "Elven")
            daemon.journal.close()

    def test_at_depot_caravan_none_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.poller = mock.Mock()
            daemon.poller.last_state = {
                "caravans": {"list": [
                    {"id": 1, "race": "Human",
                     "state": "approaching"}]}}
            self.assertIsNone(daemon._at_depot_caravan())
            daemon.poller.last_state = None
            self.assertIsNone(daemon._at_depot_caravan())
            daemon.poller = None
            self.assertIsNone(daemon._at_depot_caravan())
            daemon.journal.close()


class TradingWiringTests(unittest.TestCase):
    """Trading wiring: the daemon's trading cache (buy list, depot,
    caravan, broker, agreement plan) from a full collect, and the
    per-tick nobles probe cache."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _state(self, season="Autumn", citizens=9, drink=64, food=93,
               wood=86, buildings=None):
        return {"status": {"season": season, "year": 125,
                           "year_tick": 214190,
                           "population": {"citizens": citizens}},
                "stocks": {"drink_units": drink, "food_units": food,
                           "wood_units": wood, "stone_units": 40,
                           "metal_bar_units": 0, "cloth_units": 5,
                           "thread_units": 0},
                "buildings": buildings or []}

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def test_compute_trading_buy_list_no_depot(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.poller = mock.Mock()
            daemon.poller.last_state = {}
            cache = daemon._compute_trading(self._state())
            self.assertIsNotNone(cache.get("buy"))
            self.assertEqual(cache.get("next_caravan_race"), "dwarf")
            self.assertFalse(cache.get("depot"))
            self.assertIsNone(cache.get("caravan"))
            self.assertIsNone(cache.get("broker"))
            self.assertFalse(cache.get("leader_available"))
            # The sell list is honestly unavailable, not faked:
            # no depot and no caravan, so the item-values probe
            # is gated off entirely (trading-probe-latency) and
            # the status names the gate.
            self.assertIsNone(cache.get("sell"))
            self.assertIn("no trade depot or caravan yet",
                          cache.get("sell_status", ""))
            self.assertIsNotNone(cache.get("agreement_plan"))
            # The presentation is built from the same plan and cached
            # next to it: headline + named options, never a bare list.
            pres = cache.get("agreement_presentation")
            self.assertIsNotNone(pres)
            self.assertTrue(pres.get("headline"))
            self.assertIn("accept_plan", [o["option"] for o in
                                          pres.get("options") or []])
            self._close(daemon)

    def test_compute_trading_depot_and_caravan(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.poller = mock.Mock()
            daemon.poller.last_state = {
                "caravans": {"list": [
                    {"id": 2, "race": "Dwarven", "civ_name": "Test",
                     "state": "at_depot", "time_remaining_ticks": 30000,
                     "days_remaining": 25,
                     "summary": "dwarven caravan at the depot"}]}}
            buildings = [{"id": 12, "type": "TradeDepot",
                          "center": [97, 108, 175]}]
            cache = daemon._compute_trading(
                self._state(buildings=buildings))
            self.assertTrue(cache.get("depot"))
            self.assertIsNotNone(cache.get("caravan"))
            self.assertEqual(cache["caravan"]["id"], 2)
            self._close(daemon)

    def test_compute_trading_observe_buildings_dict(self):
        # The real observe state carries buildings as a dict
        # ({"summary": [...], "list": [...]}); the depot must be
        # read from the list key, not missed by iterating keys.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.poller = mock.Mock()
            daemon.poller.last_state = {}
            buildings = {"summary": [{"type": "TradeDepot",
                                      "count": 1}],
                         "list": [{"id": 12, "type": "TradeDepot",
                                   "center": [97, 108, 175]}]}
            cache = daemon._compute_trading(
                self._state(buildings=buildings))
            self.assertTrue(cache.get("depot"))
            self._close(daemon)

    def test_nobles_cached_per_tick(self):
        # One probe per planner tick serves the manager, broker,
        # and leader reads; a second read in the same tick does
        # not re-probe.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            probe = {"ok": True, "nobles": {
                "MANAGE_PRODUCTION": [{"id": 1, "name": "Mgr",
                                       "unit_id": 5}],
                "TRADE": [{"id": 2, "name": "Urist Broker",
                           "unit_id": 6}],
                "MEET_WORKERS": [{"id": 3, "name": "Leader",
                                  "unit_id": 7}]}}
            calls = {"n": 0}

            def fake_nobles(client, timeout=30.0):
                calls["n"] += 1
                return probe

            with mock.patch("dfagent_harness.actions.nobles",
                            side_effect=fake_nobles):
                self.assertTrue(daemon._manager_present())
                self.assertEqual(daemon._broker_name(), "Urist Broker")
                self.assertTrue(daemon._leader_available())
                self.assertEqual(calls["n"], 1)
            self._close(daemon)

    def test_broker_none_when_unappointed(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            probe = {"ok": True, "nobles": {
                "MANAGE_PRODUCTION": [{"id": 1, "unit_id": 5}],
                "TRADE": [],
                "MEET_WORKERS": []}}
            with mock.patch("dfagent_harness.actions.nobles",
                            return_value=probe):
                self.assertIsNone(daemon._broker_name())
                self.assertFalse(daemon._leader_available())
            self._close(daemon)

    def test_broker_present_tri_state(self):
        # R2-5: the planner appoints only on a known-absent
        # broker. _broker_name's None conflates absent with a
        # failed probe; _broker_present must not.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            cases = [
                ({"ok": True, "nobles": {"TRADE": [
                    {"id": 2, "name": "Urist Broker",
                     "unit_id": 6}]}}, True),
                ({"ok": True, "nobles": {"TRADE": []}}, False),
                ({"ok": False, "error": "boom"}, None),
            ]
            for probe, want in cases:
                with self.subTest(want=want):
                    daemon._nobles_cache = (-1, None)
                    with mock.patch(
                            "dfagent_harness.actions.nobles",
                            return_value=probe):
                        self.assertIs(daemon._broker_present(),
                                      want)
            self._close(daemon)


class DepotPlanDerivationTests(unittest.TestCase):
    """Depot wiring: Daemon._derive_depot_plan runs the wagon-path
    probe against verified rects and caches the plan_depot result.
    Fail closed at every step; a probe failure is a status, never
    a dead tick."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _state(self):
        return {"status": {"season": "Autumn", "year": 125,
                           "year_tick": 214190,
                           "population": {"citizens": 9}},
                "stocks": {"drink_units": 64, "food_units": 93,
                           "wood_units": 86, "stone_units": 40,
                           "metal_bar_units": 0, "cloth_units": 5,
                           "thread_units": 0},
                "buildings": []}

    def _ctx(self, stockpiles=None, entrance=(95, 95, 175)):
        from dfagent_harness.placement import ScoreContext
        return ScoreContext(
            centre=(95, 95), surface_z=175,
            stockpiles=stockpiles if stockpiles is not None else [
                {"categories": ["finished_goods"],
                 "pos": [100, 100, 175], "size": 25}],
            entrance=entrance)

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def test_depot_exists_skips_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._score_ctx = self._ctx()
            with mock.patch(
                    "dfagent_harness.placement.find_sites",
                    side_effect=AssertionError("must not probe")):
                plan, status = daemon._derive_depot_plan(
                    self._state(), True)
            self.assertIsNone(plan)
            self.assertEqual(status, "depot already built")
            self._close(daemon)

    def test_no_placement_context_is_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            plan, status = daemon._derive_depot_plan(
                self._state(), False)
            self.assertIsNone(plan)
            self.assertIn("no placement context", status)
            self._close(daemon)

    def test_find_sites_gets_the_named_depot_radius(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._score_ctx = self._ctx()
            with mock.patch(
                    "dfagent_harness.placement.find_sites",
                    return_value={"sites": [],
                                  "radius_honored": True,
                                  "radius_clipped": {}}) as find:
                plan, status = daemon._derive_depot_plan(
                    self._state(), False)
            self.assertIsNone(plan)
            self.assertEqual(find.call_args.kwargs["search_radius"],
                             daemon_mod.DEPOT_PLAN_RADIUS)
            self.assertIn("within 20 tiles", status)
            self.assertIn("nothing beyond it", status)
            self._close(daemon)

    def test_unhonoured_radius_is_a_status_and_never_probes(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._score_ctx = self._ctx()
            with mock.patch(
                    "dfagent_harness.placement.find_sites",
                    return_value={
                        "sites": [{"pos": [40, 40, 175],
                                   "reachable": True}],
                        "radius_honored": False,
                        "radius_used": 5,
                        "radius_clipped": {"west": 15}}), \
                    mock.patch(
                        "dfagent_harness.depot_probe."
                        "plan_depot_from_probe",
                        side_effect=AssertionError(
                            "an unhonoured radius must not probe")):
                plan, status = daemon._derive_depot_plan(
                    self._state(), False)
            # The refusal is a cached plan, not a side status.
            self.assertIsNotNone(plan)
            self.assertFalse(plan["buildable"])
            self.assertIsNone(plan["site"])
            self.assertFalse(plan["radius_honored"])
            self.assertEqual(plan["radius_clipped"], {"west": 15})
            self.assertIn("cannot be honoured", status)
            self.assertIn("20", status)
            self.assertIn("west 15", status)
            self.assertIn("refusing", status)
            self._close(daemon)

    def test_no_trade_stockpile_is_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._score_ctx = self._ctx(stockpiles=[
                {"categories": ["food"], "pos": [90, 90, 175],
                 "size": 25},
                {"categories": ["wood"], "pos": [95, 95, 175],
                 "size": 25}])
            with mock.patch(
                    "dfagent_harness.placement.find_sites",
                    return_value={"sites": [
                        {"pos": [40, 40, 175], "width": 5,
                         "height": 5}]}):
                plan, status = daemon._derive_depot_plan(
                    self._state(), False)
            self.assertIsNone(plan)
            self.assertIn("no trade stockpile", status)
            self._close(daemon)

    def test_no_entrance_is_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._score_ctx = self._ctx(entrance=None)
            with mock.patch(
                    "dfagent_harness.placement.find_sites",
                    return_value={"sites": [
                        {"pos": [40, 40, 175], "width": 5,
                         "height": 5}]}):
                plan, status = daemon._derive_depot_plan(
                    self._state(), False)
            self.assertIsNone(plan)
            self.assertIn("no planned fort entrance", status)
            self._close(daemon)

    def test_happy_path_plans_and_caches(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._score_ctx = self._ctx()
            daemon._placement_cache = {"from": [95, 95, 175]}
            wanted = {"buildable": True,
                      "site": {"pos": (40, 40, 175),
                               "wagon_path_length": 37},
                      "material": {"stock": "stone_units"},
                      "summary": "buildable at (40, 40, 175)"}
            calls = {"find": 0, "plan": 0}

            def fake_find(client, kind, w, h, centre, z, from_pos,
                          limit=5, ctx=None, search_radius=None):
                calls["find"] += 1
                self.assertEqual(kind, "depot")
                self.assertEqual((w, h), (5, 5))
                self.assertEqual(centre, (95, 95))
                # The radius is the constant, not a default.
                self.assertEqual(search_radius,
                                 daemon_mod.DEPOT_PLAN_RADIUS)
                return {"sites": [{"pos": [40, 40, 175], "width": 5,
                                   "height": 5}],
                        "radius_honored": True,
                        "radius_clipped": {}}

            def fake_plan(client, state, rects, stockpile_pos=None,
                          corridor=None, max_steps=None, timeout=30.0,
                          radius=None, radius_honored=True,
                          radius_clipped=None):
                calls["plan"] += 1
                self.assertEqual(radius,
                                 daemon_mod.DEPOT_PLAN_RADIUS)
                self.assertIs(radius_honored, True)
                self.assertEqual(radius_clipped, {})
                self.assertEqual(rects, [[40, 40, 175]])
                self.assertEqual(stockpile_pos, [100, 100, 175])
                self.assertEqual(corridor,
                                 [[95, 95, 175], [95, 95, 175]])
                return {"plan": wanted, "candidates": [],
                        "sites_checked": 1, "legal": 1}

            with mock.patch("dfagent_harness.placement.find_sites",
                            side_effect=fake_find), \
                    mock.patch(
                        "dfagent_harness.depot_probe."
                        "plan_depot_from_probe",
                        side_effect=fake_plan):
                plan, status = daemon._derive_depot_plan(
                    self._state(), False)
                self.assertEqual(plan, wanted)
                self.assertIn("buildable", status)
                # Second call reuses the cache: no second probe.
                plan2, _ = daemon._derive_depot_plan(
                    self._state(), False)
                self.assertEqual(plan2, wanted)
            self.assertEqual(calls, {"find": 1, "plan": 1})
            self._close(daemon)

    def test_probe_failure_is_status_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._score_ctx = self._ctx()
            with mock.patch(
                    "dfagent_harness.placement.find_sites",
                    side_effect=RuntimeError("slice render failed")):
                plan, status = daemon._derive_depot_plan(
                    self._state(), False)
            self.assertIsNone(plan)
            self.assertIn("depot probe failed", status)
            self._close(daemon)

    def test_compute_trading_carries_depot_plan(self):
        # _compute_trading returns the derived plan + status in
        # the cache (no placement context here, so the status
        # names the block rather than a plan).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.poller = mock.Mock()
            daemon.poller.last_state = {}
            cache = daemon._compute_trading(self._state())
            self.assertIsNone(cache.get("depot_plan"))
            self.assertIn("no placement context",
                          cache.get("depot_plan_status", ""))
            self._close(daemon)


class FarmPlanDerivationTests(unittest.TestCase):
    """Farm wiring: Daemon._derive_farm_plan derives the season
    plan for the planner tick (planner-farm-rule-alignment,
    2026-12-04) — the same plan the farm task plants from — and
    caches it. No probes when no plot needs a crop; a probe
    failure is None + a journal event, never a dead tick."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _state(self, plots):
        return {"status": {"season": "Autumn", "year": 125,
                           "year_tick": 214190,
                           "population": {"citizens": 9}},
                "stocks": {"drink_units": 64, "food_units": 93},
                "buildings": {"list": plots}}

    def _plot(self, bid, crop_index=-1, crop=None, stage=3):
        plot = {"id": bid, "type": "FarmPlot",
                "x1": 90, "y1": 90, "z": 174,
                "x2": 92, "y2": 92,
                "construction_stage": stage,
                "crop_index": crop_index}
        if crop is not None:
            plot["crop"] = crop
        return plot

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def test_no_built_plots_is_empty_no_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch.object(
                    daemon, "_season_plan",
                    side_effect=AssertionError("must not probe")):
                self.assertEqual(
                    daemon._derive_farm_plan(self._state([])), {})
            self._close(daemon)

    def test_all_plots_growing_brewable_is_empty_no_probe(self):
        # Every built plot already grows a brewable: nothing
        # needs a crop, so no probes run.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state([self._plot(21, crop_index=100,
                                            crop="BILBERRY")])
            with mock.patch.object(
                    daemon, "_season_plan",
                    side_effect=AssertionError("must not probe")):
                self.assertEqual(daemon._derive_farm_plan(state), {})
            self._close(daemon)

    def test_needy_plot_plans_and_caches(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state([self._plot(21)])
            wanted = {21: {"plant": "MUSHROOM_HELMET_PLUMP",
                           "why": "staple, food and drink"}}
            calls = {"n": 0}

            def fake_plan(state_arg, plots):
                calls["n"] += 1
                self.assertIs(state_arg, state)
                self.assertEqual(len(plots), 1)
                self.assertEqual(plots[0]["id"], 21)
                return wanted

            with mock.patch.object(daemon, "_season_plan",
                                   side_effect=fake_plan):
                self.assertEqual(daemon._derive_farm_plan(state),
                                 wanted)
                # Second call reuses the cache: no second probe.
                self.assertEqual(daemon._derive_farm_plan(state),
                                 wanted)
            self.assertEqual(calls["n"], 1)
            self._close(daemon)

    def test_new_plot_after_cache_reprobes(self):
        # A plot built since the cache needs a fresh plan, not a
        # missing entry: the cached keys no longer cover the
        # built plots, so the plan is recomputed.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            first = {21: {"plant": "MUSHROOM_HELMET_PLUMP",
                          "why": "staple, food and drink"}}
            second = {21: {"plant": "MUSHROOM_HELMET_PLUMP",
                           "why": "staple, food and drink"},
                      22: {"plant": "BILBERRY",
                           "why": "variety, drink variety"}}
            plans = [first, second]
            with mock.patch.object(
                    daemon, "_season_plan",
                    side_effect=lambda s, p: plans.pop(0)):
                self.assertEqual(daemon._derive_farm_plan(
                    self._state([self._plot(21)])), first)
                self.assertEqual(daemon._derive_farm_plan(
                    self._state([self._plot(21), self._plot(22)])),
                    second)
            self.assertEqual(plans, [])
            self._close(daemon)

    def test_cache_expiry_reprobes(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state([self._plot(21)])
            calls = {"n": 0}

            def fake_plan(s, p):
                calls["n"] += 1
                return {21: {"plant": "BILBERRY",
                             "why": "variety, drink variety"}}

            with mock.patch.object(daemon, "_season_plan",
                                   side_effect=fake_plan):
                daemon._derive_farm_plan(state)
                daemon._farm_plan_at -= 1000.0  # past the interval
                daemon._derive_farm_plan(state)
            self.assertEqual(calls["n"], 2)
            self._close(daemon)

    def test_probe_failure_is_none_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state([self._plot(21)])
            daemon.journal.log_event = mock.Mock()
            with mock.patch.object(
                    daemon, "_season_plan",
                    side_effect=RuntimeError("probe_site failed")):
                self.assertIsNone(daemon._derive_farm_plan(state))
            daemon.journal.log_event.assert_called_once()
            args, _ = daemon.journal.log_event.call_args
            self.assertEqual(args[0], "farm_plan_error")
            self._close(daemon)

    def test_malformed_buildings_is_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch.object(
                    daemon, "_season_plan",
                    side_effect=AssertionError("must not probe")):
                self.assertEqual(
                    daemon._derive_farm_plan({"buildings": "junk"}),
                    {})
            self._close(daemon)


class DeriveSitesNoCitizenTests(unittest.TestCase):
    """LP-20 (2026-11-29): _derive_sites with 0 citizens must
    complete, not die on list(None). Live, the sole citizen went
    insane, so dfhack.units.isCitizen no longer counts him and
    the collect lists 0 citizens; placement_anchor then returns
    from_pos=None BY DESIGN. The old cache build did
    list(from_pos) unguarded, killing every planner tick (game
    frozen at tick 162827) before planner.tick was called."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.server = mock.Mock()
        daemon.server.spatial_cache = {
            "areas": {"surface_z": 175, "areas": []}}
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _state(self):
        # Buildings present (so the anchor is the building
        # centroid) but NO citizen positions: the 0-citizen fort.
        return {"buildings": {"list": [
            {"center": [97, 97, 175], "type": "Workshop"}]},
                "units": {"citizens": []}}

    def test_no_citizens_completes_with_from_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            seen: list = []

            def fake_find(client, kind, w, h, centre, z, from_pos,
                          limit=5, ctx=None, **kwargs):
                seen.append(from_pos)
                return {"sites": []}

            with mock.patch(
                    "dfagent_harness.placement.find_sites",
                    side_effect=fake_find), \
                    mock.patch(
                        "dfagent_harness.sites.derive_sites",
                        return_value={}):
                out = daemon._derive_sites(self._state())
            self.assertIsInstance(out, dict)
            # The find_sites calls got the None from-point (and
            # handled it as reachability_unchecked), and the
            # placement cache carries None instead of crashing.
            self.assertTrue(seen)
            self.assertTrue(all(p is None for p in seen))
            self.assertIsNone(daemon._placement_cache["from"])
            self._close(daemon)


class DeriveSellListTests(unittest.TestCase):
    """Trading value-read wiring (2026-11-29): _derive_sell_list
    runs the per-item value probe, groups it, filters
    can_trade-False goods, and builds the sell list — failing
    closed at every step (probe failure is a status, never a
    dead tick)."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.server = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _goblet(self, **over):
        rec = {
            "id": 1, "type": "GOBLET", "subtype": 0,
            "name": "copper goblet",
            "material": "INORGANIC:COPPER", "mat_type": 0,
            "mat_index": 1, "material_value": 2, "quality": 0,
            "stack_size": 1, "value": 20, "base_value": 20,
            "weight": 2, "weight_source": "calculateWeight",
            "artifact": False, "foreign": False,
            "on_ground": False, "in_container": False,
            "empty": None, "can_trade": True, "mandated": False,
            "container_material": None, "decorations": [],
            "meal_ingredients": None,
        }
        rec.update(over)
        return rec

    def _state(self):
        return {"stocks": {}, "status": {}}

    def test_probe_ok_builds_sell_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            dump = {"ok": True, "records": [
                self._goblet(),
                self._goblet(id=2, name="iron goblet",
                             material="INORGANIC:IRON",
                             material_value=10, value=30,
                             can_trade=False)]}
            with mock.patch(
                    "dfagent_harness.observe.run_item_values_dump",
                    return_value=dump) as probe:
                sell, status = daemon._derive_sell_list(
                    self._state(), None)
            self.assertEqual(probe.call_count, 1)
            self.assertIsNotNone(sell)
            self.assertEqual(
                status, "sell list derived from the item-values probe")
            names = [g["name"] for g in sell["sell"]]
            self.assertIn("copper goblet", names)
            # The can_trade-False good is filtered BEFORE
            # build_sell_list, so it appears in neither list.
            all_names = names + [g["name"]
                                 for g in sell["never_sell"]]
            self.assertNotIn("iron goblet", all_names)
            goblet = [g for g in sell["sell"]
                      if g["name"] == "copper goblet"][0]
            self.assertEqual(goblet["value"], 20)
            self.assertEqual(goblet["weight"], 2)
            self.assertEqual(goblet["density"], 10.0)
            self._close(daemon)

    def test_probe_failure_is_status_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            with mock.patch(
                    "dfagent_harness.observe.run_item_values_dump",
                    return_value={"ok": False,
                                  "error": "boom"}):
                sell, status = daemon._derive_sell_list(
                    self._state(), None)
            self.assertIsNone(sell)
            self.assertIn("sell list probe failed", status)
            self._close(daemon)

    def test_goods_cached_within_interval(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = mock.Mock()
            dump = {"ok": True,
                    "records": [self._goblet()]}
            with mock.patch(
                    "dfagent_harness.observe.run_item_values_dump",
                    return_value=dump) as probe:
                daemon._derive_sell_list(self._state(), None)
                daemon._derive_sell_list(self._state(), None)
                self.assertEqual(probe.call_count, 1)
                # Force staleness: the probe runs again.
                daemon._item_values_at = time.monotonic() - 601.0
                daemon._derive_sell_list(self._state(), None)
                self.assertEqual(probe.call_count, 2)
            self._close(daemon)

    def test_no_client_is_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            # client stays None: no probe, no crash.
            sell, status = daemon._derive_sell_list(
                self._state(), None)
            self.assertIsNone(sell)
            self.assertIn("no DFHack client", status)
            self._close(daemon)


class PlannerLoopTracebackTests(unittest.TestCase):
    """LP-20 (2026-11-29): a failing _planner_tick must log its
    traceback in the journal, not just the exception string — the
    bare "{exc}" hid the failing site and cost a 40-minute
    hand-diagnosis."""

    def test_tick_failure_logs_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = DaemonConfig(planner_interval=0.02)
            daemon = Daemon(config=cfg, state_dir=Path(tmp))
            daemon._pause_guard = lambda: None
            daemon._planner_tick = mock.Mock(
                side_effect=RuntimeError("boom-tick-failed"))
            thread = threading.Thread(target=daemon._planner_loop)
            thread.start()
            time.sleep(0.3)
            daemon._stop.set()
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
            details = [e["detail"] for e in
                       daemon.journal.recent_events(limit=10)
                       if e["kind"] == "daemon_error"]
            self.assertTrue(details, "no daemon_error logged")
            self.assertIn("boom-tick-failed", details[0])
            self.assertIn("Traceback", details[0])
            self.assertIn("_planner_tick", details[0])
            daemon.journal.close()
            daemon.store.close()


class HistoryWiringTests(unittest.TestCase):
    """Fortress history wiring: the season-boundary write, the
    run-end partial write, and the evidence each record is built
    from (store deaths, bus events, journal decisions)."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _state(self, year, year_tick, drink, food, wood, pop):
        # Live shape (scratch-verified 2026-12-12): status
        # population is a dict, never a bare int. The old int
        # fixture shared the code's wrong assumption and hid
        # population-end=None on every real season record.
        return {"status": {"year": year, "year_tick": year_tick,
                           "population": {"citizens": pop,
                                          "animals": 0}},
                "stocks": {"drink_units": drink, "food_units": food,
                           "wood_units": wood}}

    def test_season_end_values_live_and_malformed(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            stocks, pop = daemon._season_end_values(
                self._state(125, 101323, 37, 32, 123, 7))
            self.assertEqual(stocks, {"drink": 37, "food": 32,
                                      "wood": 123})
            self.assertEqual(pop, 7)
            for bad in (None, "7", True, -1, {}, {"citizens": "7"},
                        {"citizens": True}, {"citizens": -1},
                        {"animals": 3}):
                state = {"status": {"population": bad},
                         "stocks": {"drink_units": True,
                                    "food_units": -1,
                                    "wood_units": "3"}}
                stocks, pop = daemon._season_end_values(state)
                self.assertEqual(stocks, {}, repr(bad))
                self.assertIsNone(pop, repr(bad))
            for bad_state in ({}, {"status": None, "stocks": None},
                              {"status": "x", "stocks": [1]}):
                stocks, pop = daemon._season_end_values(bad_state)
                self.assertEqual(stocks, {})
                self.assertIsNone(pop)
            self._close(daemon)

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def test_tracker_in_init(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self.assertIsNotNone(daemon._season_tracker)
            self.assertEqual(daemon._season_start, {})
            self.assertIsNone(daemon._last_full_state)
            self._close(daemon)

    def test_seed_season_tracker_from_partial(self):
        # LP-8: a restart across a boundary seeds the tracker from
        # the latest partial record, so the first observe in the
        # new season closes it and the complete record lands.
        # The closing collect is one tick into Summer, so the
        # current stocks win the end-values race (closest to the
        # boundary) over the partial's mid-Spring capture.
        from dfagent_harness.history import (build_season_record,
                                             write_season_record)
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            partial = build_season_record(
                125, "Spring", partial=True, tick_end=50000,
                stocks_start={"drink": 60, "food": 0, "wood": 3},
                stocks_end={"drink": 64, "food": 93, "wood": 86})
            write_season_record(Path(tmp), partial)
            daemon._seed_season_tracker()
            self.assertEqual(daemon._season_tracker.current_key(),
                             (125, "Spring"))
            # The first Summer observe closes Spring completely.
            daemon._write_season_if_ended(
                self._state(125, 100800, 10, 20, 30, 10))
            record = read_season_record(Path(tmp), 125, "Spring")
            self.assertFalse(record["partial"])
            self.assertEqual(record["tick_start"], 0)
            self.assertEqual(record["tick_end"], 100799)
            self.assertEqual(record["stocks"]["end"],
                             {"drink": 10, "food": 20, "wood": 30})
            self._close(daemon)

    def test_seed_from_earliest_partial_uses_its_end_values(self):
        # LP-8 correction (live 2026-11-29): the old run's stop
        # writes a partial for the season it stopped in, so the
        # latest partial is usually the CURRENT season — seeding
        # it closes nothing. Seeding the EARLIEST partial closes
        # the ended season, and its end values (captured 16 ticks
        # before the boundary) win over a collect 50k ticks into
        # the next season.
        from dfagent_harness.history import (build_season_record,
                                             write_season_record)
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            spring = build_season_record(
                126, "Spring", partial=True, tick_end=99984,
                stocks_start={"drink": 0, "food": 2, "wood": 86},
                stocks_end={"drink": 3, "food": 9, "wood": 86})
            summer = build_season_record(
                126, "Summer", partial=True, tick_start=100800,
                tick_end=155707,
                stocks_start={"drink": 3, "food": 9, "wood": 86},
                stocks_end={"drink": 0, "food": 4, "wood": 86})
            write_season_record(Path(tmp), spring)
            write_season_record(Path(tmp), summer)
            daemon._seed_season_tracker()
            self.assertEqual(daemon._season_tracker.current_key(),
                             (126, "Spring"))
            daemon._write_season_if_ended(
                self._state(126, 157000, 0, 4, 86, 20))
            record = read_season_record(Path(tmp), 126, "Spring")
            self.assertFalse(record["partial"])
            self.assertEqual(record["tick_end"], 100799)
            self.assertEqual(record["stocks"]["end"],
                             {"drink": 3, "food": 9, "wood": 86})
            # Summer stays partial until Autumn.
            self.assertTrue(
                read_season_record(Path(tmp), 126,
                                   "Summer")["partial"])
            self._close(daemon)

    def test_sweep_closes_two_ended_partials(self):
        # A restart spanning two boundaries: the tracker closes
        # the seeded season, the sweep closes the other ended
        # partial (oldest first), each keeping its own partial
        # end values.
        from dfagent_harness.history import (build_season_record,
                                             write_season_record)
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            for season, end in (("Spring", 99984),
                                ("Summer", 201000)):
                rec = build_season_record(
                    126, season, partial=True, tick_end=end,
                    stocks_start={"drink": 0, "food": 2,
                                  "wood": 86},
                    stocks_end={"drink": 3, "food": 9,
                                "wood": 86})
                write_season_record(Path(tmp), rec)
            daemon._seed_season_tracker()
            daemon._write_season_if_ended(
                self._state(126, 250000, 0, 4, 86, 20))
            for season in ("Spring", "Summer"):
                record = read_season_record(Path(tmp), 126, season)
                self.assertFalse(record["partial"])
                self.assertEqual(record["stocks"]["end"],
                                 {"drink": 3, "food": 9,
                                  "wood": 86})
            self._close(daemon)

    def test_seed_season_tracker_skips_complete(self):
        # A complete latest record never seeds: its season already
        # ended and was written, and re-closing it would rewrite
        # it with new-season end stocks.
        from dfagent_harness.history import (build_season_record,
                                             write_season_record)
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            complete = build_season_record(
                125, "Spring",
                stocks_start={"drink": 60, "food": 0, "wood": 3},
                stocks_end={"drink": 64, "food": 93, "wood": 86})
            write_season_record(Path(tmp), complete)
            daemon._seed_season_tracker()
            self.assertIsNone(
                daemon._season_tracker.current_key())
            self._close(daemon)

    def test_seed_seeds_earlier_partial_past_complete(self):
        # An earlier partial still seeds even when a later season
        # is already complete: the unclosed season is the one
        # that needs closing.
        from dfagent_harness.history import (build_season_record,
                                             write_season_record)
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            partial = build_season_record(
                125, "Spring", partial=True, tick_end=50000,
                stocks_start={"drink": 60, "food": 0, "wood": 3},
                stocks_end={"drink": 64, "food": 93, "wood": 86})
            complete = build_season_record(
                125, "Summer",
                stocks_start={"drink": 64, "food": 93, "wood": 86},
                stocks_end={"drink": 70, "food": 80, "wood": 86})
            write_season_record(Path(tmp), partial)
            write_season_record(Path(tmp), complete)
            daemon._seed_season_tracker()
            self.assertEqual(daemon._season_tracker.current_key(),
                             (125, "Spring"))
            self._close(daemon)

    def test_seed_season_tracker_no_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._seed_season_tracker()
            self.assertIsNone(
                daemon._season_tracker.current_key())
            self._close(daemon)

    def test_record_recent_deaths_reads_bus_type(self):
        # LP-9: the death loop read ev["kind"] while bus events
        # carry "type" — no death was ever recorded (Store deaths
        # 0 rows; events.jsonl held 593 unit_death events). A
        # bus-shaped event records the death; a "kind"-shaped one
        # (the old fake) does not; a repeat for the same unit does
        # not double-record.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._recent_events = [
                {"kind": "unit_death", "tick": 59000,
                 "data": {"unit_id": 5}},
            ]
            daemon._record_recent_deaths(60000)
            self.assertEqual(daemon.store.deaths(), [])
            daemon._recent_events = [
                {"type": "unit_death", "tick": 60000,
                 "data": {"unit_id": 7}},
                {"type": "new_arrival", "tick": 60001,
                 "data": {"unit_id": 42}},
            ]
            daemon._record_recent_deaths(60000)
            deaths = daemon.store.deaths()
            self.assertEqual(len(deaths), 1)
            self.assertEqual(deaths[0]["unit_id"], 7)
            self.assertEqual(deaths[0]["tick"], 60000)
            daemon._record_recent_deaths(60000)
            self.assertEqual(len(daemon.store.deaths()), 1)
            self._close(daemon)

    def test_record_recent_deaths_records_fort(self):
        # Fort attribution (2026-12-04): the sweep records the
        # death under the fort the daemon passes (the snapshot's
        # collect save_dir); without one the row is
        # unattributed ('') and the diary falls back to the year
        # filter.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._recent_events = [
                {"type": "unit_death", "tick": 60000,
                 "data": {"unit_id": 7}},
            ]
            daemon._record_recent_deaths(
                60000, fort="region5-00245-04-20-00245-06-05")
            deaths = daemon.store.deaths()
            self.assertEqual(len(deaths), 1)
            self.assertEqual(
                deaths[0]["fort"],
                "region5-00245-04-20-00245-06-05")
            daemon._recent_events = [
                {"type": "unit_death", "tick": 60000,
                 "data": {"unit_id": 8}},
            ]
            daemon._record_recent_deaths(60000)
            got = {d["unit_id"]: d for d in daemon.store.deaths()}
            self.assertEqual(got[8]["fort"], "")
            self._close(daemon)

    def test_second_death_63_ticks_later_does_not_carry_first_announcement(self):
        # Death-cause misattribution (2026-12-05, live S2): Cog
        # (unit 14183) died 63 ticks after Bëmbul (unit 10358)
        # with no own evidence, and the old reports fallback
        # recorded Bëmbul's announcement as Cog's cause. The
        # sweep records each death from its own unit's history
        # only: the first death keeps its wounds cause, the
        # second gets the plain unknown — no "last report", no
        # other dwarf's name. Histories are the live pair's last
        # samples (Bëmbul: 3 wounds; Cog: thirst 5910, hunger
        # 6587, sleepiness 45308, no wounds), unit ids 7/8
        # standing in for 10358/14183.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.store.record_unit_history(
                59000, 7, pos=[90, 100, 175],
                thirst=17198, hunger=36975,
                wounds=[{"id": 52, "parts": 1},
                        {"id": 53, "parts": 1},
                        {"id": 54, "parts": 1}],
                name="Bëmbul Libashuzol", profession="Hunter")
            daemon.store.record_unit_history(
                59000, 8, pos=[90, 100, 175],
                thirst=5910, hunger=6587, sleepiness=45308,
                name="Cog Kêshshakkilrud",
                profession="Dwarven Child")
            daemon._recent_events = [
                {"type": "unit_death", "tick": 60000,
                 "data": {"unit_id": 7}},
                {"type": "unit_death", "tick": 60063,
                 "data": {"unit_id": 8}},
            ]
            daemon._record_recent_deaths(60000)
            deaths = {d["unit_id"]: d
                      for d in daemon.store.deaths()}
            self.assertEqual(len(deaths), 2)
            self.assertEqual(
                deaths[7]["cause"],
                "died of wounds (3 wounds in the last sample)")
            self.assertEqual(deaths[7]["tick"], 60000)
            self.assertEqual(
                deaths[8]["cause"],
                "unknown cause — no need at threshold, no wounds "
                "in the last sample")
            self.assertEqual(deaths[8]["tick"], 60063)
            self.assertNotIn("Bëmbul", deaths[8]["cause"])
            self.assertNotIn("last report", deaths[8]["cause"])
            self._close(daemon)

    def _snapshot_state(self):
        return {"status": {"year_tick": 1000, "year": 127,
                           "season": 0, "fort_name": "Test",
                           "population": 13},
                "units": {"citizens": []},
                "buildings": {"list": []},
                "reports": {"announcements": [
                    {"text": "Rîsen Erithkûbuk has died",
                     "year": 1052, "time": 342554}]}}

    def _snap(self):
        return {"text": "SNAP", "sections": {}, "tokens": 0,
                "wire_tokens": 0, "tick": 1000, "cuts": [],
                "suggestion": "", "cost": {}}

    def test_record_snapshot_with_dict_announcements(self):
        # The live call chain: _record_snapshot used to build the
        # reports list from state["reports"]["announcements"]
        # (dicts) and pass it to _record_recent_deaths — the
        # chain that killed 8 ticks (2026-12-02). A dict
        # announcement must still not raise and the death must
        # still record; since the 2026-12-05 cross-unit fix the
        # cause is the plain unknown from the unit's own history,
        # never the announcement's text.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            daemon.store.record_unit_history(
                59000, 7, pos=[90, 100, 175])
            daemon._recent_events = [
                {"type": "unit_death", "tick": 60000,
                 "data": {"unit_id": 7}},
            ]
            with mock.patch(
                    "dfagent_harness.assembler.assemble",
                    return_value=self._snap()), \
                    mock.patch(
                        "dfagent_harness.assembler.sample_daily_days",
                        return_value=[]):
                text = daemon._record_snapshot(
                    self._snapshot_state())
            self.assertEqual(text, "SNAP")
            deaths = daemon.store.deaths()
            self.assertEqual(len(deaths), 1)
            self.assertEqual(
                deaths[0]["cause"],
                "unknown cause — no need at threshold, no wounds "
                "in the last sample")
            self.assertNotIn("Rîsen", deaths[0]["cause"])
            self._close(daemon)

    def test_record_snapshot_death_failure_journaled(self):
        # _record_snapshot promises failures are logged, never
        # fatal to the tick — the unwrapped _record_recent_deaths
        # call broke that promise for 8 ticks (2026-12-02,
        # daemon_error 2026-2255). A failure inside death
        # recording is journaled as death_record_error and the
        # snapshot still lands.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            with mock.patch(
                    "dfagent_harness.assembler.assemble",
                    return_value=self._snap()), \
                    mock.patch(
                        "dfagent_harness.assembler.sample_daily_days",
                        return_value=[]), \
                    mock.patch.object(
                        daemon, "_record_recent_deaths",
                        side_effect=RuntimeError("boom")):
                text = daemon._record_snapshot(
                    self._snapshot_state())
            self.assertEqual(text, "SNAP")
            events = daemon.journal.recent_events()
            kinds = [e["kind"] for e in events]
            self.assertIn("death_record_error", kinds)
            detail = next(e["detail"] for e in events
                          if e["kind"] == "death_record_error")
            self.assertIn("boom", detail)
            self.assertIn("RuntimeError", detail)
            self._close(daemon)

    def test_record_snapshot_section_failure_journaled(self):
        # assemble-section-guard: a section builder raising
        # inside _record_snapshot still lands the snapshot —
        # the section renders unavailable — and the failure is
        # journaled as snapshot_error naming the section, so a
        # degrading section is visible, not silent. The
        # malformed shape is the no-mock one from the assembler
        # tests: a buildings list that is an int breaks the
        # materials, buildings, and jobs builders plus the
        # suggestion (which checks for a Still). The real
        # assemble runs here (no mock): the snapshot text lands
        # and the journal rows prove the daemon wiring, not just
        # the assembler.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            state = self._snapshot_state()
            state["buildings"] = {"list": 5}
            # The materials builder only reads the buildings list
            # when stocks exist (no stocks means no next job to
            # consider), so the fixture needs live-shaped stocks
            # for the bad list to break it.
            state["stocks"] = {"drink_units": 9, "food_units": 25,
                               "wood_units": 211, "stone_units": 500}
            # The jobs builder only reads the buildings list when
            # jobs exist (no jobs key means the designed
            # missing-section path, not a guard degradation).
            state["jobs"] = {"list": [{"type": "Mine", "id": 1}],
                             "manager_orders": []}
            # The fixture's population is an int, which the live
            # collect never produces — but the real
            # sample_daily_days runs here (no mock), and it reads
            # population as a dict. Give it the live shape.
            state["status"]["population"] = {"citizens": 13,
                                             "animals": 0}
            text = daemon._record_snapshot(state)
            self.assertIsNotNone(text)
            self.assertIn("Buildings: unavailable", text)
            self.assertIn("Jobs: unavailable", text)
            events = daemon.journal.recent_events()
            details = [e["detail"] for e in events
                       if e["kind"] == "snapshot_error"]
            for name in ("materials", "buildings", "jobs",
                         "suggestion"):
                self.assertTrue(
                    any(f"assemble section {name} failed" in d
                        for d in details),
                    name)
            self.assertTrue(
                all("TypeError: 'int' object is not iterable" in d
                    for d in details))
            self._close(daemon)

    def test_record_snapshot_passes_cached_gather_box(self):
        # Gather-box guidance: the snapshot carries the
        # daemon's cached derived box (the previous tick's —
        # the snapshot is recorded before planner.tick runs),
        # so the LOOP line can name the alternative area. A
        # fresh daemon has no box yet and passes None.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            box = (171, 127, 65, 181, 137, 65)
            daemon._gather_box = box
            with mock.patch(
                    "dfagent_harness.assembler.assemble",
                    return_value=self._snap()) as assemble, \
                    mock.patch(
                        "dfagent_harness.assembler.sample_daily_days",
                        return_value=[]):
                text = daemon._record_snapshot(
                    self._snapshot_state())
            self.assertEqual(text, "SNAP")
            self.assertEqual(
                assemble.call_args.kwargs["gather_box"], box)
            daemon._gather_box = None
            with mock.patch(
                    "dfagent_harness.assembler.assemble",
                    return_value=self._snap()) as assemble, \
                    mock.patch(
                        "dfagent_harness.assembler.sample_daily_days",
                        return_value=[]):
                text = daemon._record_snapshot(
                    self._snapshot_state())
            self.assertEqual(text, "SNAP")
            self.assertIsNone(
                assemble.call_args.kwargs["gather_box"])
            self._close(daemon)

    def test_boundary_write_lands_complete_record(self):
        # Spring (ticks 0..100799) ends when the first Summer
        # collect arrives: a complete record with this tick's
        # stocks/population, eventless when nothing happened.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            spring = self._state(125, 50000, 60, 90, 80, 9)
            summer = self._state(125, 100800, 64, 93, 86, 10)
            daemon._write_season_if_ended(spring)
            self.assertIsNone(
                read_season_record(Path(tmp), 125, "Spring"))
            daemon._write_season_if_ended(summer)
            record = read_season_record(Path(tmp), 125, "Spring")
            self.assertIsNotNone(record)
            self.assertFalse(record["partial"])
            self.assertEqual(record["tick_start"], 0)
            self.assertEqual(record["tick_end"], 100799)
            self.assertEqual(record["stocks"]["end"],
                             {"drink": 64, "food": 93, "wood": 86})
            self.assertEqual(record["population"]["end"], 10)
            self.assertTrue(record["eventless"])
            self.assertEqual(record["events"], [])
            self.assertEqual(record["jobs"],
                             {"completed": 0, "failed": 0,
                              "by_type": {}})
            md, js = Path(tmp) / "history" / "125-spring.md", \
                Path(tmp) / "history" / "125-spring.json"
            self.assertTrue(md.exists())
            self.assertTrue(js.exists())
            self._close(daemon)

    def test_boundary_record_includes_death_and_bus_events(self):
        # A death in the store (with the cause + a named dwarf) and
        # bus events in the season's tick range land in the record;
        # a Summer event and a bus unit_death (the store owns deaths)
        # do not.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.store.record_death(
                absolute_tick(125, 60000), 7, "drowned", "")
            daemon.store.record_unit_history(
                absolute_tick(125, 60000), 7,
                name="Urist McDwarf")
            events = [
                {"type": "new_arrival", "tick": 70000, "year": 125,
                 "data": {"unit_id": 42, "name": "Migrant Name",
                          "race": "Human"}},
                {"type": "caravan", "tick": 80000, "year": 125,
                 "data": {"caravan": {"id": 3},
                          "summary": "Human caravan at the depot"}},
                {"type": "new_arrival", "tick": 150000, "year": 125,
                 "data": {"unit_id": 43, "name": "Summer Migrant"}},
                {"type": "unit_death", "tick": 60000, "year": 125,
                 "data": {"unit_id": 7, "name": "Urist McDwarf"}},
                # Causal-linking identity (R2-27): a citizen
                # migrant is an arrival, a completion's worker_id
                # is its unit, and a same-tick event from another
                # year is not this record's event.
                {"type": "citizen_new", "tick": 71000, "year": 125,
                 "data": {"unit_id": 44, "name": "Citizen Migrant",
                          "profession": "Miner"}},
                {"type": "job_completed", "tick": 72000,
                 "year": 125,
                 "data": {"job_id": 85, "job_type": "Drink2",
                          "worker_id": 44}},
                {"type": "new_arrival", "tick": 73000, "year": 124,
                 "data": {"unit_id": 45, "name": "Last Year"}},
            ]
            with open(Path(tmp) / "events.jsonl", "w") as fh:
                for ev in events:
                    fh.write(json.dumps(ev) + "\n")
            daemon._write_season_if_ended(self._state(125, 50000,
                                                      60, 90, 80, 9))
            daemon._write_season_if_ended(self._state(125, 100800,
                                                      64, 93, 86, 10))
            record = read_season_record(Path(tmp), 125, "Spring")
            kinds = [e["kind"] for e in record["events"]]
            self.assertEqual(kinds, ["death", "arrival", "arrival",
                                     "completion", "caravan"])
            death = record["events"][0]
            self.assertEqual(death["dwarf"], "Urist McDwarf")
            self.assertEqual(death["detail"], "drowned")
            self.assertEqual(death["unit_id"], 7)
            arrival = record["events"][1]
            self.assertEqual(arrival["dwarf"], "Migrant Name")
            self.assertEqual(arrival["unit_id"], 42)
            citizen = record["events"][2]
            self.assertEqual(citizen["dwarf"], "Citizen Migrant")
            self.assertEqual(citizen["unit_id"], 44)
            completion = record["events"][3]
            self.assertEqual(completion["unit_id"], 44)
            self.assertEqual(completion["detail"], "Drink2")
            self.assertEqual(record["events"][4]["detail"],
                             "Human caravan at the depot")
            self.assertEqual(record["events"][4]["caravan_id"], 3)
            self._close(daemon)

    def test_boundary_record_producers_birth_mood_siege_liaison_trade(self):
        # R2-27 producers: every history kind the bus/journal
        # already carries lands in the record, with identity.
        # Shapes are the live ones: strange_mood carries
        # dwarf_id/dwarf_name/mood_type/stage (events.py mood
        # diff), a baby citizen_new carries profession "Dwarven
        # Baby", the eventful invasion carries args=["GOBLIN"],
        # report announcements carry announcement_type + text
        # (birth/liaison phrasings from the live corpus in
        # test_day_events), and a trade is a journaled ok
        # trade_confirm decision.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            events = [
                # Mood start, then that dwarf's completion: the
                # mood_outcome causal pair.
                {"type": "strange_mood", "tick": 10000, "year": 125,
                 "data": {"dwarf_id": 44,
                          "dwarf_name": "Citizen Migrant",
                          "mood_type": "Fey", "stage": "claimed"}},
                {"type": "job_completed", "tick": 20000,
                 "year": 125,
                 "data": {"job_id": 90, "job_type": "ConstructBed",
                          "worker_id": 44}},
                # A baby is a birth (identity = the baby), and
                # its announcement 100 ticks later is the same
                # birth, not a second event.
                {"type": "citizen_new", "tick": 30000, "year": 125,
                 "data": {"unit_id": 201, "name": "Kib Testbaby",
                          "profession": "Dwarven Baby"}},
                {"type": "report", "tick": 30100, "year": 125,
                 "data": {"text": "Bëmbul Test, Fish Cleaner has "
                                  "given birth to a girl.",
                          "announcement_type": "BIRTH_CITIZEN"}},
                # A birth with no baby diff (daemon down): the
                # announcement alone still records it.
                {"type": "report", "tick": 50000, "year": 125,
                 "data": {"text": "Urist Test, Miner has given "
                                  "birth to a boy.",
                          "announcement_type": "BIRTH_CITIZEN"}},
                # An animal birth is never a citizen birth, typed
                # or not.
                {"type": "report", "tick": 51000, "year": 125,
                 "data": {"text": "The stray dog has given birth "
                                  "to puppies.",
                          "announcement_type": "BIRTH_ANIMAL"}},
                {"type": "report", "tick": 51100, "year": 125,
                 "data": {"text": "The stray cat has given birth "
                                  "to kittens."}},
                # Liaison arrival, typed and untyped.
                {"type": "report", "tick": 60000, "year": 125,
                 "data": {"text": "The outpost liaison Dîshmab "
                                  "Cattentad from Umshadònul has "
                                  "arrived.",
                          "announcement_type": "LIAISON_ARRIVAL"}},
                # Siege: the invasion event, and its prose report
                # 50 ticks later is the same siege.
                {"type": "invasion", "tick": 70000, "year": 125,
                 "data": {"args": ["GOBLIN"]}},
                {"type": "report", "tick": 70050, "year": 125,
                 "data": {"text": "The siege has begun!"}},
                # A typed caravan report is not a liaison, and a
                # mood announcement is not a second mood (the
                # strange_mood diff owns mood starts).
                {"type": "report", "tick": 80000, "year": 125,
                 "data": {"text": "A caravan from Umshadònul has "
                                  "arrived.",
                          "announcement_type": "CARAVAN_ARRIVAL"}},
                {"type": "report", "tick": 81000, "year": 125,
                 "data": {"text": "Citizen Migrant has been "
                                  "taken by a fey mood!",
                          "announcement_type": "STRANGE_MOOD"}},
                # Malformed rows never produce an event.
                {"type": "strange_mood", "tick": True, "year": 125,
                 "data": {"dwarf_id": 44}},
                {"type": "report", "tick": 82000, "year": 125,
                 "data": {"text": 42,
                          "announcement_type": ["BIRTH_CITIZEN"]}},
                {"type": "invasion", "tick": 83000, "year": 124,
                 "data": {"args": ["ELF"]}},
            ]
            with open(Path(tmp) / "events.jsonl", "w") as fh:
                for ev in events:
                    fh.write(json.dumps(ev) + "\n")
            # Trade: one ok trade_confirm is a trade; a refused
            # one and another year's are not.
            for tick, year, ok in ((65000, 125, True),
                                   (66000, 125, False),
                                   (67000, 124, True)):
                d = Decision(4, "production", "trade", "caravan",
                             "trade_confirm", {}, "trade:confirm")
                daemon.journal.log_decision(
                    d, tick=tick, year=year, ok=ok,
                    fallback_reason="decider_rule")
            daemon._write_season_if_ended(self._state(125, 50000,
                                                      60, 90, 80, 9))
            daemon._write_season_if_ended(self._state(125, 100800,
                                                      64, 93, 86, 10))
            record = read_season_record(Path(tmp), 125, "Spring")
            kinds = [e["kind"] for e in record["events"]]
            self.assertEqual(
                kinds,
                ["mood", "completion", "birth", "birth", "liaison",
                 "trade", "siege"])
            mood, completion, baby, announced, liaison, trade, \
                siege = record["events"]
            self.assertEqual(mood["unit_id"], 44)
            self.assertEqual(mood["dwarf"], "Citizen Migrant")
            self.assertEqual(mood["detail"], "Fey claimed")
            self.assertEqual(completion["unit_id"], 44)
            self.assertEqual(baby["unit_id"], 201)
            self.assertEqual(baby["dwarf"], "Kib Testbaby")
            self.assertNotIn("unit_id", announced)
            self.assertIn("given birth to a boy",
                          announced["detail"])
            self.assertIn("outpost liaison", liaison["detail"])
            self.assertEqual(trade["tick"], 65000)
            self.assertEqual(siege["detail"], "invasion: GOBLIN")
            # The stronger causal rule links live-shaped events:
            # mood -> completion, same unit.
            from dfagent_harness.history import causal_links
            links = causal_links(Path(tmp))
            mood_links = [link for link in links
                          if link["relation"] == "mood_outcome"]
            self.assertEqual(len(mood_links), 1)
            self.assertEqual(mood_links[0]["strength"], "same_unit")
            self.assertEqual(mood_links[0]["tick_gap"], 10000)
            self._close(daemon)

    def test_jobs_and_buildings_from_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            d = Decision(1, "needs", "build a still", "drink low",
                         "build_workshop", {"kind": "Still"},
                         "drink:build")
            daemon.journal.log_decision(d, tick=1000, year=125,
                                        ok=True, fallback_reason="decider_rule")
            d2 = Decision(1, "needs", "brew drink", "drink low",
                          "queue_job", {}, "drink:brew")
            daemon.journal.log_decision(d2, tick=2000, year=125,
                                        ok=True, fallback_reason="decider_rule")
            daemon.journal.log_decision(d2, tick=3000, year=125,
                                        ok=False, fallback_reason="decider_rule")
            # A Summer decision must not count for Spring.
            daemon.journal.log_decision(d, tick=150000, year=125,
                                        ok=True, fallback_reason="decider_rule")
            daemon._write_season_if_ended(self._state(125, 50000,
                                                      60, 90, 80, 9))
            daemon._write_season_if_ended(self._state(125, 100800,
                                                      64, 93, 86, 10))
            record = read_season_record(Path(tmp), 125, "Spring")
            self.assertEqual(record["jobs"]["completed"], 2)
            self.assertEqual(record["jobs"]["failed"], 1)
            self.assertEqual(record["jobs"]["by_type"],
                             {"build_workshop": 1, "queue_job": 2})
            self.assertEqual(record["buildings"],
                             [{"kind": "build_workshop", "count": 1}])
            self._close(daemon)

    def test_season_start_falls_back_to_previous_record(self):
        # No daemon memory: the Summer record's start values come
        # from the Spring record file's end values.
        with tempfile.TemporaryDirectory() as tmp:
            from dfagent_harness.history import (
                build_season_record, write_season_record)
            spring = build_season_record(
                125, "Spring", population_end=9,
                stocks_end={"drink": 60, "food": 90, "wood": 80})
            write_season_record(Path(tmp), spring)
            daemon = self._daemon(tmp)
            record = daemon._build_season_record(
                125, "Summer", self._state(125, 150000, 64, 93, 86,
                                           10))
            self.assertIsNotNone(record)
            self.assertEqual(record["stocks"]["start"],
                             {"drink": 60, "food": 90, "wood": 80})
            self.assertEqual(record["population"]["start"], 9)
            self._close(daemon)

    def test_partial_write_on_stop_after_sigterm_flag(self):
        # Regression (live 2026-11-29): the SIGTERM handler sets
        # _stop BEFORE stop() runs, so guarding stop() on _stop
        # made every SIGTERM shutdown return early — no partial
        # record, no shutdown quicksave, no daemon_stopped (count
        # 0 across 162 starts). stop() must run its cleanup even
        # when _stop is already set.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            summer = self._state(125, 150000, 64, 93, 86, 10)
            daemon._write_season_if_ended(summer)
            daemon._last_full_state = summer
            daemon._stop.set()  # as the SIGTERM handler does
            daemon.stop()
            record = read_season_record(Path(tmp), 125, "Summer")
            self.assertIsNotNone(record)
            self.assertTrue(record["partial"])
            # And stop() is still idempotent: a second call is a
            # no-op, not a second write.
            daemon.stop()

    def test_partial_write_on_stop(self):
        # The run-end partial record for the current season, from
        # the last full collect; a later boundary write replaces it.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            summer = self._state(125, 150000, 64, 93, 86, 10)
            daemon._write_season_if_ended(summer)
            daemon._last_full_state = summer
            daemon.stop()
            record = read_season_record(Path(tmp), 125, "Summer")
            self.assertIsNotNone(record)
            self.assertTrue(record["partial"])
            self.assertEqual(record["tick_end"], 150000)
            self.assertEqual(record["stocks"]["end"],
                             {"drink": 64, "food": 93, "wood": 86})
            # The tracker was primed to Summer, so a later Summer
            # boundary write (via _record_snapshot's hook path)
            # replaces the partial with the complete record.
            daemon2 = self._daemon(tmp)
            daemon2._write_season_if_ended(self._state(125, 150000,
                                                       64, 93, 86, 10))
            daemon2._write_season_if_ended(self._state(125, 201600,
                                                       70, 95, 88, 11))
            record = read_season_record(Path(tmp), 125, "Summer")
            self.assertFalse(record["partial"])
            self.assertEqual(record["tick_end"], 201599)
            self._close(daemon2)


class GatherBoxTests(unittest.TestCase):
    """_derive_gather_box (LP-4): the richest UNMARKED brewable
    cluster, never the first shrub in probe order, never
    min-citizen-z, and None when nothing brewable is left unmarked
    (so the planner skips gather instead of re-designating the
    same marked box). The ground level comes from
    placement_anchor (the ground building z) first and the areas'
    surface_z second; all levels are probed and the richest box
    wins — the areas' surface_z alone is not trusted (live
    2026-11-29 it pinned z170 while the fort lives at z175)."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _areas(self, surface_z=175):
        return {"surface_z": surface_z,
                "areas": [{"kind": "surface",
                           "bbox": {"x0": 0, "y0": 0,
                                    "x1": 192, "y1": 192}}]}

    def _shrub(self, x, y, z=175, marked=False, brewable=True,
               species="BILBERRY", dead=False):
        return {"pos": [x, y, z], "des": [x, y, z], "marked": marked,
                "species": species, "brewable": brewable, "dead": dead}

    def _state(self):
        # A miner at z170 must NOT drag the box down (LP-4): the
        # level comes from placement_anchor (first citizen here —
        # no buildings in this fixture), not min-citizen-z.
        return {"units": {"citizens": [
            {"pos": [97, 97, 175]}, {"pos": [60, 60, 170]}]}}

    def _box(self, daemon, shrubs):
        probe = {"ok": True, "field": _shrub_field(shrubs)}
        with mock.patch("dfagent_harness.actions._run_helper",
                        return_value=probe) as run:
            box = daemon._derive_gather_box(self._state())
            return box, run

    def test_richest_unmarked_brewable_cluster_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            # Cluster A first in probe order (the old code anchored
            # on shrubs[0]); cluster B is richer and must win.
            shrubs = [self._shrub(50, 50), self._shrub(51, 50),
                      self._shrub(50, 51),
                      self._shrub(100, 100), self._shrub(101, 100),
                      self._shrub(100, 101), self._shrub(101, 101),
                      self._shrub(102, 100), self._shrub(100, 102),
                      self._shrub(100, 100, marked=True),
                      self._shrub(101, 101, marked=True)]
            box, run = self._box(daemon, shrubs)
            self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            # The probe ran at the areas' surface z, not the
            # miner's z170.
            self.assertEqual(run.call_args[0][2]["levels"], [175])
            self._close(daemon)

    def test_fully_marked_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            shrubs = [self._shrub(100, 100, marked=True),
                      self._shrub(101, 100, marked=True)]
            box, _ = self._box(daemon, shrubs)
            self.assertIsNone(box)
            self._close(daemon)

    def test_no_brewable_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            shrubs = [self._shrub(100, 100, brewable=False,
                                  species="DIMPLE_CUP"),
                      self._shrub(101, 100, brewable=False,
                                  species="QUARRY_BUSH")]
            box, _ = self._box(daemon, shrubs)
            self.assertIsNone(box)
            self._close(daemon)

    def test_malformed_entries_skipped(self):
        # Malformed-input rule: a bad entry never counts and never
        # crashes the derivation; the valid brewables still win.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            shrubs = [{"pos": "bad", "marked": False,
                       "brewable": True},
                      {"pos": [100, 100, 175], "marked": "yes",
                       "brewable": True},
                      {"marked": False, "brewable": True},
                      {"pos": [100, 100, 175], "marked": False,
                       "brewable": "yes"},
                      self._shrub(100, 100), self._shrub(101, 100)]
            box, _ = self._box(daemon, shrubs)
            self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            self._close(daemon)

    def test_no_areas_anchors_on_first_citizen(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            # No server, no buildings: placement_anchor falls to
            # the first citizen's z (175), not min-citizen-z (170).
            shrubs = [self._shrub(100, 100, z=175)]
            with mock.patch("dfagent_harness.actions._run_helper",
                            return_value={"ok": True,
                                          "field": _shrub_field(shrubs)}) as run:
                box = daemon._derive_gather_box(self._state())
            self.assertEqual(run.call_args[0][2]["levels"], [175])
            self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            self._close(daemon)

    def test_both_levels_probed_richest_wins(self):
        # Live 2026-11-29: buildings at z175, areas surface_z 170
        # (pinned wrong by the sliding unit_history window). Both
        # levels are probed and the z175 box — 6 brewables vs 2 —
        # wins.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(170)
            state = {"units": {"citizens": [
                        {"pos": [97, 97, 175]}, {"pos": [60, 60, 170]}]},
                     "buildings": {"list": [
                        {"center": [97, 97, 175]},
                        {"center": [98, 98, 175]},
                        {"center": [96, 96, 175]}]}}

            shrubs = [self._shrub(100, 100), self._shrub(101, 100),
                      self._shrub(100, 101), self._shrub(101, 101),
                      self._shrub(102, 100), self._shrub(100, 102),
                      self._shrub(50, 50, z=170),
                      self._shrub(51, 50, z=170)]
            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True,
                                  "field": _shrub_field(shrubs)}) as run:
                box = daemon._derive_gather_box(state)
            # One probe_shrubs call carrying every candidate
            # level (gather-box-cost: was one probe per level).
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args[0][1], "probe_shrubs.lua")
            self.assertEqual(sorted(run.call_args[0][2]["levels"]),
                             [170, 175])
            self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            self._close(daemon)

    def test_no_positions_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = {"units": {"citizens": [{}, {"pos": None}]}}
            with mock.patch("dfagent_harness.actions._run_helper") as run:
                self.assertIsNone(daemon._derive_gather_box(state))
            run.assert_not_called()
            self._close(daemon)

    # LP-26 Run B, 2026-12-02: the game clears a shrub's gather
    # designation when the GatherPlants job spawns, so `marked`
    # alone can never mean "already has a job" — the derivation
    # must exclude shrubs with a queued GatherPlants job, or it
    # re-derives the same box and spawns duplicates (live: one
    # box designated 12 times, 13 shrubs x 14 jobs).
    def _job(self, x, y, z=175, type_="GatherPlants"):
        return {"id": 9000 + x, "type": type_, "pos": [x, y, z]}

    def _state_with_jobs(self, jobs):
        state = self._state()
        state["jobs"] = {"list": jobs}
        return state

    def test_jobbed_shrubs_excluded_richest_unjobbed_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            # Cluster A is richer but every shrub already has a
            # queued GatherPlants job; cluster B is poorer and
            # free — B must win, not A re-designated.
            shrubs = [self._shrub(100, 100), self._shrub(101, 100),
                      self._shrub(100, 101), self._shrub(101, 101),
                      self._shrub(102, 100), self._shrub(100, 102),
                      self._shrub(50, 50), self._shrub(51, 50),
                      self._shrub(50, 51)]
            jobs = [self._job(100, 100), self._job(101, 100),
                    self._job(100, 101), self._job(101, 101),
                    self._job(102, 100), self._job(100, 102)]
            probe = {"ok": True, "field": _shrub_field(shrubs)}
            with mock.patch("dfagent_harness.actions._run_helper",
                            return_value=probe):
                box = daemon._derive_gather_box(
                    self._state_with_jobs(jobs))
            # Cluster B wins; the (51, 50) anchor is nearest the
            # fort centre among its tied anchors.
            self.assertEqual(box, (46, 45, 175, 56, 55, 175))
            self._close(daemon)

    def test_fully_jobbed_brewables_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            shrubs = [self._shrub(100, 100), self._shrub(101, 100)]
            jobs = [self._job(100, 100), self._job(101, 100)]
            probe = {"ok": True, "field": _shrub_field(shrubs)}
            with mock.patch("dfagent_harness.actions._run_helper",
                            return_value=probe):
                box = daemon._derive_gather_box(
                    self._state_with_jobs(jobs))
            self.assertIsNone(box)
            self._close(daemon)

    # Sterile-shrub gather, 2026-12-05: a DEAD shrub (tiletype
    # ShrubDead) can never yield a GatherPlants job, so it counts
    # in no pool — a box anchored on dead shrubs would send the
    # model to burn the job timeout. Scratch-proved on an S2
    # backup: 665/665 dead shrubs never jobbed.
    def test_dead_shrubs_excluded_richest_live_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            # Cluster A is richer but every shrub is dead; cluster
            # B is poorer and live — B must win, not A.
            shrubs = [self._shrub(100, 100, dead=True),
                      self._shrub(101, 100, dead=True),
                      self._shrub(100, 101, dead=True),
                      self._shrub(101, 101, dead=True),
                      self._shrub(102, 100, dead=True),
                      self._shrub(100, 102, dead=True),
                      self._shrub(50, 50), self._shrub(51, 50),
                      self._shrub(50, 51)]
            box, _ = self._box(daemon, shrubs)
            # Cluster B wins; the (51, 50) anchor is nearest the
            # fort centre among its tied anchors (same shape as
            # the jobbed-exclusion test below).
            self.assertEqual(box, (46, 45, 175, 56, 55, 175))
            self._close(daemon)

    def test_all_dead_brewables_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            shrubs = [self._shrub(100, 100, dead=True),
                      self._shrub(101, 100, dead=True)]
            box, _ = self._box(daemon, shrubs)
            self.assertIsNone(box)
            self._close(daemon)

    def test_dead_flag_absent_reads_as_live(self):
        # Fail open: an entry with no `dead` flag (old probe) is
        # live, so the derivation still gathers from it.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            shrubs = [{"pos": [100, 100, 175], "des": [100, 100, 175],
                       "marked": False, "species": "BILBERRY",
                       "brewable": True}]
            box, _ = self._box(daemon, shrubs)
            self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            self._close(daemon)

    def test_malformed_job_entries_skipped(self):
        # Malformed-input rule: a bad job entry never excludes a
        # shrub and never crashes the derivation; a FellTree job
        # at the same tile is not a gather job and excludes
        # nothing.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            shrubs = [self._shrub(100, 100), self._shrub(101, 100)]
            jobs = ["bad", {"type": "GatherPlants"},
                    {"type": "GatherPlants", "pos": [100, 100]},
                    {"type": "GatherPlants",
                     "pos": [101, 100, 175, 9]},
                    {"type": "GatherPlants",
                     "pos": [101, True, 175]},
                    self._job(100, 100, type_="FellTree")]
            probe = {"ok": True, "field": _shrub_field(shrubs)}
            with mock.patch("dfagent_harness.actions._run_helper",
                            return_value=probe):
                box = daemon._derive_gather_box(
                    self._state_with_jobs(jobs))
            # The (100,100) entry has a 2-int pos (malformed) and
            # the FellTree does not count: both shrubs stay
            # candidates and the box covers them.
            self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            self._close(daemon)

    def test_missing_jobs_section_behaves_as_before(self):
        # No jobs section at all: fail open toward gathering, as
        # before — the box comes from the unmarked shrubs.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            shrubs = [self._shrub(100, 100), self._shrub(101, 100)]
            box, _ = self._box(daemon, shrubs)
            self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            self._close(daemon)


class TaskGatherSurfaceTests(unittest.TestCase):
    """task:gather derives its surface level from the live state
    (never the hardcoded 175, never min-citizen-z). The fixture
    fort is Udibendok-shaped (live VG-53, 2026-12-01): 7
    buildings dug in at z49, 5 on the surface at z50, areas
    surface_z 50 — so a hardcoded 175 would probe solid rock
    and a miner's z would probe the wrong level."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.client = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _areas(self, surface_z=50):
        return {"surface_z": surface_z,
                "areas": [{"kind": "surface",
                           "bbox": {"x0": 0, "y0": 0,
                                    "x1": 192, "y1": 192}}]}

    def _state(self, citizens):
        buildings = ([{"center": [40 + i, 40, 49]}
                      for i in range(7)]
                     + [{"center": [40 + i, 50, 50]}
                        for i in range(5)])
        return {"units": {"citizens": citizens},
                "buildings": {"list": buildings}}

    def _run_gather(self, daemon, state):
        """Run task:gather with the game stubbed. Returns
        (result, probe_calls, act_calls)."""
        calls = {"probe": [], "act": []}

        def _probe(client, name, params, **kw):
            calls["probe"].append(params)
            z = params["levels"][0]
            return {"ok": True,
                    "field": _shrub_field(
                        [{"pos": [100, 100, z], "brewable": True,
                          "edible": True, "marked": False,
                          "dead": False}])}

        def _fake_act(client, action_name, **kw):
            calls["act"].append((action_name, kw))
            return actions.ActionResult(
                ok=True, action=action_name, before={}, after={},
                reason=f"{action_name} done")

        with mock.patch("dfagent_harness.daemon.observe.collect",
                        return_value=state), \
            mock.patch("dfagent_harness.daemon.act",
                       side_effect=_fake_act), \
            mock.patch("dfagent_harness.read_safety.paused_read",
                       side_effect=lambda client, fn: fn()), \
            mock.patch("dfagent_harness.actions._run_helper",
                       side_effect=_probe):
            return daemon.run_task("gather"), calls

    def test_no_citizens_probes_the_derived_surface(self):
        # No citizens at all: the old code fell back to a
        # hardcoded 175 and found nothing. The derived level
        # (buildings + areas, z50) must win.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = \
                self._areas()
            result, calls = self._run_gather(
                daemon, self._state([]))
            self.assertTrue(result["ok"])
            self.assertEqual(calls["probe"][0]["levels"][0], 50)
            self.assertEqual(result["box"],
                             [95, 95, 50, 105, 105, 50])
            self._close(daemon)

    def test_miner_below_ground_does_not_drag_the_probe_down(self):
        # A miner at z45 must not drag the probe to z45 while
        # the buildings say the surface is z50 (LP-10's lesson:
        # min-citizen-z pinned 170 while the fort lived at 175).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = \
                self._areas()
            state = self._state([{"pos": [60, 60, 45]},
                                 {"pos": [97, 97, 50]}])
            result, calls = self._run_gather(daemon, state)
            self.assertTrue(result["ok"])
            self.assertEqual(calls["probe"][0]["levels"][0], 50)
            self.assertEqual(result["box"],
                             [95, 95, 50, 105, 105, 50])
            self._close(daemon)

    def test_nothing_derivable_fails_honestly(self):
        # No buildings, no areas cache, no citizens: no level
        # can be derived, so the task fails naming that instead
        # of probing a guessed level.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = {"units": {"citizens": []},
                     "buildings": {"list": []}}
            result, calls = self._run_gather(daemon, state)
            self.assertFalse(result["ok"])
            self.assertIn("nothing to gather", result["reason"])
            self.assertEqual(calls["probe"], [])
            self._close(daemon)


class TaskBrewGuardTests(unittest.TestCase):
    """task:brew's daemon guard counts HELD brews (queued + in
    flight), not queued brews only. The hole: a brew claimed onto
    a citizen stays in the world job list until it starts, so the
    queued-only count missed it — live 2026-12-05 the model
    queued 6 more brews against 6 stacks while 6 brews were
    already in flight. The staged fort holds exactly enough for
    ONE brew (1 stack, 1 brewable plant, 1 empty barrel), so any
    single held brew must refuse and zero held must allow."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.client = mock.Mock()
        daemon.server = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _state(self, queued=(), in_flight=(), stock=1,
               queued_ids=None, in_flight_ids=None,
               queued_workers=None):
        # Exactly enough stock for `stock` brews: 1 stack, 1
        # brewable plant unit, 1 empty barrel per brew. The
        # *_ids lists (when given) put real df.job ids on the
        # entries, so a test can stage one job on both sides.
        # queued_workers (when given) puts jobs.lua's worker
        # field — the claiming dwarf's unit id — on the queued
        # entries, so a test can stage a claimed brew whose
        # citizen read has not landed.
        stocks = {"brewable_stacks": stock, "empty_barrels": stock,
                  "by_material": [
                      {"type": "PLANT",
                       "material":
                           "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
                       "brewable": True, "units": stock}]}
        return {"stocks": stocks,
                "buildings": {"list": [
                    {"id": 8, "type": "Workshop",
                     "subtype": "Still"}]},
                "units": {"citizens": [
                    {"id": 100 + i,
                     "job": {"job_type": 211, "reaction": r, **(
                         {"id": in_flight_ids[i]}
                         if in_flight_ids is not None else {})}}
                    for i, r in enumerate(in_flight)]},
                "jobs": {"list": [
                    {"job_type": 211, "reaction": r, **(
                        {"id": queued_ids[i]}
                        if queued_ids is not None else {}), **(
                        {"worker": queued_workers[i]}
                        if queued_workers is not None else {})}
                    for i, r in enumerate(queued)]},
                "status": {"year_tick": 102635}}

    def _run_brew(self, daemon, state, act_result=None):
        """Run task:brew with the game stubbed. Returns
        (result, act_mock)."""
        act_mock = mock.Mock(return_value=act_result)

        def _collect(client, sections=None):
            if sections == ("jobs",):
                return {"jobs": {"list": []}}
            if sections == ("reports",):
                return {"reports": {"reports": []}}
            return state

        patches = [
            mock.patch("dfagent_harness.daemon.observe.collect",
                       side_effect=_collect),
            mock.patch("dfagent_harness.daemon.act", act_mock),
            mock.patch("dfagent_harness.read_safety.paused_read",
                       side_effect=lambda client, fn: fn()),
            mock.patch("dfagent_harness.actions._wait_for_paused",
                       side_effect=lambda client, fn, wait: fn()),
        ]
        for p in patches:
            p.start()
        try:
            daemon._verify_task_postcondition = mock.Mock(
                return_value=None)
            return daemon.run_task("brew"), act_mock
        finally:
            for p in reversed(patches):
                p.stop()

    def test_in_flight_brew_blocks_duplicate(self):
        # The hole: 0 queued, 1 in flight — the queued-only count
        # is 0, so the old guard lets the duplicate through.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(
                in_flight=("BREW_DRINK_FROM_PLANT",))
            self.assertEqual(materials.brews_held(state), 1)
            self.assertEqual(
                materials.queued_count(
                    state["jobs"], 211, "BREW_DRINK_FROM_PLANT"),
                0)
            result, act_mock = self._run_brew(daemon, state)
            self.assertFalse(result["ok"])
            self.assertIn("cannot brew: material shortage",
                          result["reason"])
            act_mock.assert_not_called()
            self._close(daemon)

    def test_in_flight_growth_brew_blocks_duplicate(self):
        # Fruit brews (PLANT_GROWTH) hold the same stock — an
        # in-flight one must block too.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(
                in_flight=("BREW_DRINK_FROM_PLANT_GROWTH",))
            self.assertEqual(materials.brews_held(state), 1)
            result, act_mock = self._run_brew(daemon, state)
            self.assertFalse(result["ok"])
            self.assertIn("cannot brew: material shortage",
                          result["reason"])
            act_mock.assert_not_called()
            self._close(daemon)

    def test_queued_brew_still_blocks(self):
        # Regression pin: the queued case the old guard already
        # caught must keep refusing.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(
                queued=("BREW_DRINK_FROM_PLANT",))
            self.assertEqual(materials.brews_held(state), 1)
            result, act_mock = self._run_brew(daemon, state)
            self.assertFalse(result["ok"])
            self.assertIn("cannot brew: material shortage",
                          result["reason"])
            act_mock.assert_not_called()
            self._close(daemon)

    def test_claimed_brew_counts_once_guard_allows_second(self):
        # The double-count shape through the real guard: ONE real
        # brew, claimed and walking to the still — queued id 42
        # AND in flight id 42 — with stock for exactly 2 brews.
        # Before the fix the guard counted 2 held and refused
        # the second brew; after, it counts 1 held and lets it
        # through to queue_job.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(
                queued=("BREW_DRINK_FROM_PLANT",),
                in_flight=("BREW_DRINK_FROM_PLANT",),
                stock=2, queued_ids=[42], in_flight_ids=[42])
            self.assertEqual(materials.brews_held(state), 1)
            queued = actions.ActionResult(
                ok=True, action="queue_job", before={}, after={},
                reason="queued", detail={"job_ids": [43]})
            result, act_mock = self._run_brew(daemon, state,
                                              act_result=queued)
            self.assertTrue(result["ok"], result)
            self.assertEqual(
                result["reason"], "brew x1 completed on building #8")
            act_mock.assert_called_once()
            self._close(daemon)

    def test_two_real_brews_still_block(self):
        # Same entries, different job ids (queued 42, in flight
        # 43) = TWO real brews against stock for 2: held=2, so
        # the guard still refuses — the fix must never
        # under-count.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(
                queued=("BREW_DRINK_FROM_PLANT",),
                in_flight=("BREW_DRINK_FROM_PLANT",),
                stock=2, queued_ids=[42], in_flight_ids=[43])
            self.assertEqual(materials.brews_held(state), 2)
            result, act_mock = self._run_brew(daemon, state)
            self.assertFalse(result["ok"])
            self.assertIn("cannot brew: material shortage",
                          result["reason"])
            act_mock.assert_not_called()
            self._close(daemon)

    def test_observed_shape_seven_queued_one_claimed_allows_eighth(self):
        # The brief's observed shape through the real guard:
        # 7 brews queued (ids 1-7), one of them claimed and
        # walking to the still (in flight id 7), stock for
        # exactly 8 brews. The id dedupe counts 7 held, so the
        # guard lets the 8th brew through; before the dedupe it
        # counted 8 held and refused. The boundary moved by
        # exactly the double-counted 1.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(
                queued=("BREW_DRINK_FROM_PLANT",) * 7,
                in_flight=("BREW_DRINK_FROM_PLANT",),
                stock=8, queued_ids=list(range(1, 8)),
                in_flight_ids=[7])
            self.assertEqual(
                materials.queued_count(
                    state["jobs"], 211, "BREW_DRINK_FROM_PLANT"),
                7)
            self.assertEqual(
                materials.in_flight_count(
                    state["units"], 211, "BREW_DRINK_FROM_PLANT"),
                1)
            self.assertEqual(materials.brews_held(state), 7)
            queued = actions.ActionResult(
                ok=True, action="queue_job", before={}, after={},
                reason="queued", detail={"job_ids": [43]})
            result, act_mock = self._run_brew(daemon, state,
                                              act_result=queued)
            self.assertTrue(result["ok"], result)
            self.assertEqual(
                result["reason"], "brew x1 completed on building #8")
            act_mock.assert_called_once()
            self._close(daemon)

    def test_observed_shape_seven_held_refuses_at_stock_seven(self):
        # The same shape with stock for exactly 7 brews: 7
        # held is the whole stock, so the guard still refuses
        # — the boundary moved by exactly 1, not to zero.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(
                queued=("BREW_DRINK_FROM_PLANT",) * 7,
                in_flight=("BREW_DRINK_FROM_PLANT",),
                stock=7, queued_ids=list(range(1, 8)),
                in_flight_ids=[7])
            self.assertEqual(materials.brews_held(state), 7)
            result, act_mock = self._run_brew(daemon, state)
            self.assertFalse(result["ok"])
            self.assertIn("cannot brew: material shortage",
                          result["reason"])
            act_mock.assert_not_called()
            self._close(daemon)

    def test_worker_set_queued_brew_still_blocks(self):
        # Why the worker exclusion must NOT be applied: a
        # queued brew with a worker set but no citizen carrying
        # it yet (the citizen read has not landed) is a real
        # brew and must count. Excluding worker != None from
        # the queued side would read held=0 here and let the
        # guard queue a duplicate against the last barrel —
        # the safe direction flipped. Held=1, guard refuses.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state(
                queued=("BREW_DRINK_FROM_PLANT",),
                stock=1, queued_ids=[42], queued_workers=[100])
            self.assertEqual(materials.brews_held(state), 1)
            result, act_mock = self._run_brew(daemon, state)
            self.assertFalse(result["ok"])
            self.assertIn("cannot brew: material shortage",
                          result["reason"])
            act_mock.assert_not_called()
            self._close(daemon)

    def test_no_brew_held_allows_queue(self):
        # Nothing held and exactly enough stock: the guard must
        # let the brew through to queue_job, and the task runs.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = self._state()
            self.assertEqual(materials.brews_held(state), 0)
            queued = actions.ActionResult(
                ok=True, action="queue_job", before={}, after={},
                reason="queued", detail={"job_ids": [42]})
            result, act_mock = self._run_brew(daemon, state,
                                              act_result=queued)
            self.assertTrue(result["ok"], result)
            self.assertEqual(
                result["reason"],
                "brew x1 completed on building #8")
            act_mock.assert_called_once()
            call = act_mock.call_args
            self.assertEqual(call.args[1], "queue_job")
            self.assertEqual(call.kwargs["job"], "brew")
            self._close(daemon)


class GatherBoxDiagTests(unittest.TestCase):
    """The gather_box_diag journal row (VG-53 limitation 1): one
    row per _derive_gather_box call carrying the candidate levels,
    the per-level probe outcome (ok flag, shrub total, unmarked
    count, brewable-unmarked count — or the exception kind), and
    the returned box. Diagnostic only: no extra probes, the return
    value unchanged, and a logging failure never kills the tick."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _areas(self, surface_z=175):
        return {"surface_z": surface_z,
                "areas": [{"kind": "surface",
                           "bbox": {"x0": 0, "y0": 0,
                                    "x1": 192, "y1": 192}}]}

    def _shrub(self, x, y, z=175, marked=False, brewable=True,
               species="BILBERRY", dead=False):
        return {"pos": [x, y, z], "des": [x, y, z], "marked": marked,
                "species": species, "brewable": brewable, "dead": dead}

    def _state(self):
        return {"units": {"citizens": [
            {"pos": [97, 97, 175]}, {"pos": [60, 60, 170]}]}}

    def _diag_rows(self, tmp):
        import sqlite3
        return sqlite3.connect(str(Path(tmp) / "journal.db")).execute(
            "SELECT kind, detail FROM daemon_events "
            "WHERE kind = 'gather_box_diag' ORDER BY id").fetchall()

    def test_box_returned_row_carries_levels_counts_and_box(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            shrubs = [self._shrub(50, 50), self._shrub(51, 50),
                      self._shrub(50, 51),
                      self._shrub(100, 100), self._shrub(101, 100),
                      self._shrub(100, 101), self._shrub(101, 101),
                      self._shrub(102, 100), self._shrub(100, 102),
                      self._shrub(100, 100, marked=True),
                      self._shrub(101, 101, marked=True)]
            with mock.patch("dfagent_harness.actions._run_helper",
                            return_value={"ok": True, "field": _shrub_field(shrubs)}):
                box = daemon._derive_gather_box(self._state())
            self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            rows = self._diag_rows(tmp)
            self.assertEqual(len(rows), 1)
            detail = rows[0][1]
            self.assertIn("levels=[175]", detail)
            self.assertIn("z175: ok=True total=11 unmarked=9 "
                          "brewable_unmarked=9", detail)
            self.assertIn("box=(95, 95, 175, 105, 105, 175)", detail)
            self._close(daemon)

    def test_no_brewable_row_fires_with_box_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            shrubs = [self._shrub(100, 100, brewable=False,
                                  species="DIMPLE_CUP"),
                      self._shrub(101, 100, brewable=False,
                                  species="QUARRY_BUSH")]
            with mock.patch("dfagent_harness.actions._run_helper",
                            return_value={"ok": True, "field": _shrub_field(shrubs)}):
                box = daemon._derive_gather_box(self._state())
            self.assertIsNone(box)
            rows = self._diag_rows(tmp)
            self.assertEqual(len(rows), 1)
            detail = rows[0][1]
            self.assertIn("levels=[175]", detail)
            self.assertIn("z175: ok=True total=2 unmarked=2 "
                          "brewable_unmarked=0", detail)
            self.assertIn("box=None", detail)
            self._close(daemon)

    def test_probe_raising_row_names_exception_kind(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            with mock.patch("dfagent_harness.actions._run_helper",
                            side_effect=RuntimeError("boom")):
                box = daemon._derive_gather_box(self._state())
            self.assertIsNone(box)
            rows = self._diag_rows(tmp)
            self.assertEqual(len(rows), 1)
            detail = rows[0][1]
            self.assertIn("levels=[175]", detail)
            self.assertIn("error=RuntimeError", detail)
            self.assertIn("box=None", detail)
            self._close(daemon)

    def test_logging_failure_never_kills_the_derivation(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            daemon.journal.log_event = mock.Mock(
                side_effect=RuntimeError("journal down"))
            shrubs = [self._shrub(100, 100), self._shrub(101, 100)]
            with mock.patch("dfagent_harness.actions._run_helper",
                            return_value={"ok": True, "field": _shrub_field(shrubs)}):
                box = daemon._derive_gather_box(self._state())
            self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            self._close(daemon)

    def test_dug_in_fort_probes_surface_and_returns_box(self):
        # VG-53 (Udibendok, live 2026-12-01): the live diag row
        # read levels=[49] with 0 shrubs and box=None while 2236
        # shrubs stood at z50. The z49 probe is empty here and
        # the z50 probe holds the cluster — the box must come back
        # at z50.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(49)
            buildings = ([{"center": [40 + i, 40, 49]}
                          for i in range(7)]
                         + [{"center": [40 + i, 50, 50]}
                            for i in range(5)])
            state = {"buildings": {"list": buildings},
                     "units": {"citizens": [{"pos": [87, 87, 49]},
                                            {"pos": [40, 40, 49]}]}}
            shrubs50 = [self._shrub(50, 50, z=50), self._shrub(51, 50, z=50),
                        self._shrub(50, 51, z=50),
                        self._shrub(100, 100, z=50),
                        self._shrub(101, 100, z=50),
                        self._shrub(100, 101, z=50),
                        self._shrub(101, 101, z=50),
                        self._shrub(102, 100, z=50),
                        self._shrub(100, 102, z=50),
                        self._shrub(100, 100, z=50, marked=True),
                        self._shrub(101, 101, z=50, marked=True)]

            with mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True,
                                  "field": _shrub_field(shrubs50)}):
                box = daemon._derive_gather_box(state)
            # Distance-aware scoring (2026-12-12): the
            # 3-shrub cluster beside the fort beats the
            # 6-shrub cluster ~85 tiles out.
            self.assertEqual(box, (45, 45, 50, 55, 55, 50))
            rows = self._diag_rows(tmp)
            self.assertEqual(len(rows), 1)
            detail = rows[0][1]
            self.assertIn("levels=[50, 49]", detail)
            self.assertIn("z50: ok=True total=11 unmarked=9 "
                          "brewable_unmarked=9", detail)
            self.assertIn("z49: ok=True total=0 unmarked=0 "
                          "brewable_unmarked=0", detail)
            self.assertIn("box=(45, 45, 50, 55, 55, 50)", detail)
            self._close(daemon)


class GroundLevelsTests(unittest.TestCase):
    """_ground_levels (VG-53): candidate ground levels, best first.

    The anchor is the ground building z (highest corroborated),
    then the areas' surface_z, then the modal building z (the
    dug-in level — kept so the gather probe still covers it),
    then the max building z (a lone surface building's level).
    """

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _dug_in_state(self):
        # Udibendok (VG-53, live 2026-12-01): 7 buildings dug in
        # at z49, 5 on the surface at z50.
        buildings = ([{"center": [40 + i, 40, 49]} for i in range(7)]
                     + [{"center": [40 + i, 50, 50]} for i in range(5)])
        return {"buildings": {"list": buildings},
                "units": {"citizens": [{"pos": [87, 87, 49]},
                                       {"pos": [40, 40, 49]}]}}

    def _areas(self, surface_z=49):
        return {"surface_z": surface_z,
                "areas": [{"kind": "surface",
                           "bbox": {"x0": 0, "y0": 0,
                                    "x1": 192, "y1": 192}}]}

    def test_dug_in_fort_levels_start_at_surface(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            centre, levels = daemon._ground_levels(
                self._dug_in_state(), self._areas(49))
            # The centroid of all 12 building centres.
            self.assertEqual(centre, (42, 44))
            # 50 first (the surface), 49 second (the dug-in
            # level); the areas' 49 and the max 50 dedupe.
            self.assertEqual(levels, [50, 49])
            self._close(daemon)

    def test_surface_fort_levels_collapse_to_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            state = {"buildings": {"list": [
                {"center": [97, 97, 175]},
                {"center": [98, 98, 175]},
                {"center": [96, 96, 175]}]},
                     "units": {"citizens": [{"pos": [97, 97, 175]}]}}
            centre, levels = daemon._ground_levels(
                state, self._areas(175))
            self.assertEqual(centre, (97, 97))
            self.assertEqual(levels, [175])
            self._close(daemon)

    def test_no_buildings_no_citizens_falls_back_to_areas(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            centre, levels = daemon._ground_levels(
                {"units": {"citizens": []}}, self._areas(170))
            # The areas fallback centres on the Surface bbox
            # (0..192 -> 96, 96); the level is the areas' 170.
            self.assertEqual(centre, (96, 96))
            self.assertEqual(levels, [170])
            self._close(daemon)

    def test_lone_surface_building_still_listed(self):
        # Known limitation (VG-53): one surface building cannot
        # corroborate its level, so the anchor stays the modal
        # (49) — but the max building z rides as a later
        # candidate, so the gather probe still covers z50.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            buildings = ([{"center": [40 + i, 40, 49]}
                          for i in range(7)]
                         + [{"center": [40, 50, 50]}])
            state = {"buildings": {"list": buildings},
                     "units": {"citizens": [{"pos": [40, 40, 49]}]}}
            centre, levels = daemon._ground_levels(
                state, self._areas(49))
            self.assertEqual(levels, [49, 50])
            self._close(daemon)


class DigSiteTests(unittest.TestCase):
    """_derive_dig_site (LP-10): the stair goes at the
    placement_anchor level (the ground building z), not the areas'
    surface_z — live 2026-11-29 the areas pinned z170 while the
    fort lives at z175, and the gate refused every dig there
    ("tile at z170 is stone, not a floor")."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _areas(self, surface_z=170):
        return {"surface_z": surface_z,
                "areas": [{"kind": "surface",
                           "bbox": {"x0": 0, "y0": 0,
                                    "x1": 192, "y1": 192}}]}

    def _state(self, buildings=True):
        state = {"units": {"citizens": [{"pos": [97, 97, 175]}]}}
        if buildings:
            state["buildings"] = {"list": [
                {"center": [97, 97, 175]},
                {"center": [98, 98, 175]},
                {"center": [96, 96, 175]}]}
        return state

    def test_anchor_level_used_when_areas_wrong(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(170)
            site = daemon._derive_dig_site(self._state())
            self.assertIsNotNone(site)
            self.assertEqual(site["stairs"][2], 175)
            self.assertEqual(site["room"][2], 174)
            self.assertEqual(site["surface_z"], 175)
            self._close(daemon)

    def test_dug_in_fort_stair_goes_at_surface(self):
        # VG-53 (Udibendok, live 2026-12-01): 7 buildings dug in
        # at z49, 5 on the surface at z50, areas pinned at 49.
        # The stair goes at the surface (50) with the room one
        # level below (49, the dug room) — never at the modal 49
        # with the room at 48.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(49)
            buildings = ([{"center": [40 + i, 40, 49]}
                          for i in range(7)]
                         + [{"center": [40 + i, 50, 50]}
                            for i in range(5)])
            state = {"buildings": {"list": buildings},
                     "units": {"citizens": [{"pos": [87, 87, 49]}]}}
            site = daemon._derive_dig_site(state)
            self.assertIsNotNone(site)
            self.assertEqual(site["stairs"][2], 50)
            self.assertEqual(site["room"][2], 49)
            self.assertEqual(site["surface_z"], 50)
            self._close(daemon)

    def test_overshoot_level_falls_through_to_true_surface(self):
        # dig-ok1 (2026-12-04, live scratch, clean base region2):
        # beds + stockpile on a hill terrace at z176 corroborate
        # 176 (ground_building_z takes the highest corroborated
        # level), so _ground_levels returns 176 first — but the
        # stair tile at the fort centre (96, 96, 176) is open air
        # and the dig failed every tick forever ("tile at z176 is
        # air", stone 0, zero designations). The derivation must
        # fall through to 175, where the stair tile is the dug
        # down-stair ("passage") with the landing open below.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(175)
            buildings = ([{"center": [97, 97, 175]},
                          {"center": [98, 98, 175]},
                          {"center": [96, 96, 175]}]
                         + [{"center": [97, 91, 176]},
                            {"center": [97, 89, 176]},
                            {"center": [106, 78, 176]}])
            state = {"buildings": {"list": buildings},
                     "units": {"citizens": [{"pos": [97, 97, 175]}]}}

            def _classes(client, x, y, zs):
                if (x, y) == (96, 96):
                    return {176: "air", 175: "passage",
                            174: "passage"}
                return {174: "soil"}

            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=_classes), \
                    mock.patch(
                        "dfagent_harness.digging.derive_room_box",
                        return_value=(94, 96, 174, 98, 98, 174)):
                site = daemon._derive_dig_site(state)
            self.assertIsNotNone(site)
            self.assertEqual(site["stairs"], (96, 96, 175))
            self.assertEqual(site["surface_z"], 175)
            self.assertEqual(site["stage"], "room")
            self._close(daemon)

    def test_column_fallback_when_all_candidates_converge(self):
        # dig-ok1 follow-up (live scratch): once most buildings
        # sit on the hill terrace, anchor, areas, modal and max
        # ALL read 176, so the level loop has no true candidate
        # left — the centre column itself must recover 175 (the
        # highest ground-class level in the Surface range).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = {
                "surface_z": 176,
                "areas": [{"kind": "surface",
                           "bbox": {"x0": 0, "y0": 0, "x1": 192,
                                    "y1": 192, "z0": 170,
                                    "z1": 181}}]}
            buildings = [{"center": [97, 91, 176]},
                         {"center": [97, 89, 176]},
                         {"center": [106, 78, 176]},
                         {"center": [94, 89, 176]}]
            state = {"buildings": {"list": buildings},
                     "units": {"citizens": [{"pos": [97, 97, 176]}]}}

            def _classes(client, x, y, zs):
                if (x, y) == (96, 96) and zs == [176, 175]:
                    return {176: "air", 175: "passage"}
                if (x, y) == (96, 96) and len(zs) > 2:
                    # The column fallback read across the Surface
                    # range: open air above 175, dug stair at
                    # 175, stone below.
                    return {z: ("air" if z >= 176 else "passage"
                                if z == 175 else "stone")
                            for z in zs}
                if (x, y) == (96, 96):
                    return {175: "passage", 174: "passage"}
                return {174: "soil"}

            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=_classes), \
                    mock.patch(
                        "dfagent_harness.digging.derive_room_box",
                        return_value=(94, 96, 174, 98, 98, 174)):
                site = daemon._derive_dig_site(state)
            self.assertIsNotNone(site)
            self.assertEqual(site["stairs"], (96, 96, 175))
            self.assertEqual(site["surface_z"], 175)
            self.assertEqual(site["stage"], "room")
            self._close(daemon)

    def test_no_diggable_level_returns_none(self):
        # Every candidate level reads open air at the stair tile:
        # there is no dig site, and the derivation must say so
        # (None) instead of emitting a doomed dig every tick.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(175)

            def _classes(client, x, y, zs):
                return {z: "air" for z in zs}

            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=_classes):
                site = daemon._derive_dig_site(self._state())
            self.assertIsNone(site)
            self.assertIsNone(daemon._dig_site)
            self._close(daemon)

    def test_unreadable_column_falls_back_to_first_level(self):
        # An unreadable column must not kill the dig: the old
        # first level stands and the site check is the backstop
        # (the pre-fix behaviour — the gate refuses a wrong guess
        # as a precondition, never a crash).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(170)
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=RuntimeError("no game")):
                site = daemon._derive_dig_site(self._state())
            self.assertIsNotNone(site)
            self.assertEqual(site["stairs"][2], 175)
            self.assertEqual(site["stage"], "stairs")
            self._close(daemon)

    def test_falls_back_to_areas_when_no_anchor(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(170)
            # No buildings, no citizens: placement_anchor raises,
            # so the areas' level is the fallback.
            site = daemon._derive_dig_site(
                {"units": {"citizens": []}})
            self.assertIsNotNone(site)
            self.assertEqual(site["stairs"][2], 170)
            self._close(daemon)

    def test_no_areas_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self.assertIsNone(daemon._derive_dig_site(self._state()))
            self._close(daemon)

    def test_stair_moves_off_the_wagon_tile(self):
        # G3 (S1, live 2026-12-02): the fort centre is the wagon
        # tile — deriving it retries a doomed dig forever. With
        # the wagon in the state's buildings the stair goes on the
        # nearest building-free tile instead. Areas bbox 0..192
        # centres the fort at (96, 96); the wagon covers
        # 94..96 x 94..96, so ring 1's free tiles (97, 96) and
        # (96, 97) tie at distance 1 and lowest x wins: (96, 97).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(55)
            wagon = {"id": 0, "type": "Wagon", "x1": 94, "y1": 94,
                     "x2": 96, "y2": 96, "z": 55,
                     "center": [95, 95, 55]}
            state = {"buildings": {"list": [wagon]},
                     "units": {"citizens": [{"pos": [95, 95, 55]}]}}
            site = daemon._derive_dig_site(state)
            self.assertIsNotNone(site)
            self.assertEqual(site["stairs"], (96, 97, 55))
            self.assertEqual(site["stage"], "stairs")
            self.assertEqual(site["room"], (93, 94, 54, 99, 100, 54))
            # Control: the same state with a centre-only entry (no
            # rect — the old fixture shape) derives the centre.
            state["buildings"] = {"list": [
                {"center": [95, 95, 55]}]}
            site = daemon._derive_dig_site(state)
            self.assertIsNotNone(site)
            self.assertEqual(site["stairs"], (96, 96, 55))
            self._close(daemon)

    def test_upstairs_stage_when_stair_dug_soil_below(self):
        # Stair dug (passage), ground below still solid soil: the
        # next step carves the up-stair, not the room.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(170)
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    return_value={175: "passage", 174: "soil"}):
                site = daemon._derive_dig_site(self._state())
            self.assertIsNotNone(site)
            self.assertEqual(site["stage"], "upstairs")
            self._close(daemon)

    def test_room_stage_when_landing_open(self):
        # Stair dug, landing open below: the room is derived (and
        # cached); the centre probe sees soil, so it is not done.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(170)

            def _classes(client, x, y, zs):
                if (x, y) == (96, 96):
                    return {175: "passage", 174: "passage"}
                return {174: "soil"}

            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=_classes), \
                    mock.patch(
                        "dfagent_harness.digging.derive_room_box",
                        return_value=(94, 96, 174, 98, 98, 174)) as room:
                site = daemon._derive_dig_site(self._state())
            self.assertIsNotNone(site)
            self.assertEqual(site["stage"], "room")
            self.assertEqual(site["room"], (94, 96, 174, 98, 98, 174))
            self.assertEqual(room.call_count, 1)
            # Second call reuses the cached room (no re-derive).
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=_classes), \
                    mock.patch(
                        "dfagent_harness.digging.derive_room_box",
                        return_value=(1, 1, 174, 2, 2, 174)) as room2:
                site2 = daemon._derive_dig_site(self._state())
            self.assertEqual(site2["room"], (94, 96, 174, 98, 98, 174))
            self.assertEqual(room2.call_count, 0)
            self._close(daemon)

    def test_room_exhausted_when_centre_open(self):
        # LP-13: a dug-out z174 room no longer returns None — the
        # site comes back marked deep, and the planner's deep
        # branch carries the stair column down to z173 for stone.
        # G4: the deep stage is derived from the tile classes at
        # the deep column, not from jobs seen — the room-floor
        # tile (95, 96) still reads "floor" at z174, so the first
        # deep stage is "deep_stairs" even with no Dig job ever
        # observed in the snapshot jobs list.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(170)

            def _classes(client, x, y, zs):
                if (x, y) == (96, 96):
                    return {175: "passage", 174: "passage"}
                if (x, y) == (95, 96):
                    # A room-floor tile beside the stair: the deep
                    # column stands here, not on the stair (live,
                    # decision 1034).
                    return {174: "floor"}
                return {174: "open space"}

            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=_classes), \
                    mock.patch(
                        "dfagent_harness.digging.derive_room_box",
                        return_value=(94, 96, 174, 98, 98, 174)):
                site = daemon._derive_dig_site(self._state())
            self.assertIsNotNone(site)
            self.assertTrue(site.get("deep"))
            self.assertEqual(site.get("deep_stage"), "deep_stairs")
            self.assertEqual(tuple(site.get("deep_xy")), (95, 96))
            self._close(daemon)

    # G4 helpers: the S1 deep site, live 2026-12-02 (journal
    # decisions 147/150): stairs (93, 95, 55), room
    # [90, 92, 54, 92, 98, 54], deep column (92, 95). The live
    # column probe at (92, 95) read SoilStairD (STAIR_DOWN) at
    # z54 — class "passage" — and StoneWall at z53 — class
    # "stone".
    def _s1_deep_site(self):
        return {"stairs": (93, 95, 55),
                "room": (90, 92, 54, 92, 98, 54),
                "surface_z": 55, "deep": True, "deep_stage": None,
                "deep_xy": (92, 95), "reason": "g4 fixture"}

    def _s1_classes(self, top, below, centre="stone"):
        def _classes(client, x, y, zs):
            if (x, y) == (92, 95):
                return {54: top, 53: below}
            if (x, y) == (91, 95):
                return {53: centre}
            return {54: "soil", 53: "soil"}
        return _classes

    def test_deep_stage_advances_without_any_job_seen(self):
        # G4 regression: the exact S1 deadlock — decision 150 dug
        # the deep down-stair (job 823) inside one daemon tick, so
        # no snapshot ever listed a Dig job at (92, 95, 54); the
        # old machine never left "deep_stairs" and decisions 152
        # and 158 retried the identical box. With an EMPTY jobs
        # list the stage still advances on the tile classes.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            site = self._s1_deep_site()
            state = {"jobs": {"list": []}}
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=self._s1_classes("passage", "stone")):
                # The down-stair is dug (z54 passage) and the tile
                # below is still solid stone: up-stair next.
                self.assertFalse(daemon._deep_advance(site, state))
                self.assertEqual(site["deep_stage"], "deep_upstairs")
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=self._s1_classes(
                        "passage", "passage", centre="stone")), \
                    mock.patch(
                        "dfagent_harness.digging.derive_room_box",
                        return_value=(90, 92, 53, 92, 98, 53)):
                # Both stairs dug; the deep room centre is still
                # solid stone, so the room is not done.
                self.assertFalse(daemon._deep_advance(site, state))
                self.assertEqual(site["deep_stage"], "deep_room")
                self.assertEqual(site["deep_room"],
                                 [90, 92, 53, 92, 98, 53])
            self._close(daemon)

    def test_deep_stairs_stage_when_room_floor_undug(self):
        # Before decision 150: the deep column tile still reads
        # "floor" at z54, so the down-stair is next — no job
        # observation involved.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            site = self._s1_deep_site()
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=self._s1_classes("floor", "stone")):
                self.assertFalse(daemon._deep_advance(
                    site, {"jobs": {"list": []}}))
                self.assertEqual(site["deep_stage"], "deep_stairs")
            self._close(daemon)

    def test_deep_stage_holds_when_column_unreadable(self):
        # An unreadable column leaves the stage where it was —
        # never a blind advance, never a fall back to the dug
        # down-stair.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            site = self._s1_deep_site()
            site["deep_stage"] = "deep_upstairs"
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=self._s1_classes(None, None)):
                self.assertFalse(daemon._deep_advance(
                    site, {"jobs": {"list": []}}))
                self.assertEqual(site["deep_stage"], "deep_upstairs")
            site["deep_stage"] = None
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=self._s1_classes(None, None)):
                self.assertFalse(daemon._deep_advance(
                    site, {"jobs": {"list": []}}))
                self.assertIsNone(site["deep_stage"])
            self._close(daemon)

    def test_deep_room_exhausted_when_centre_open(self):
        # Both stairs dug and the whole deep room box reads
        # open: the deep site is exhausted for real.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            site = self._s1_deep_site()
            site["deep_stage"] = "deep_room"
            site["deep_room"] = (90, 92, 53, 92, 98, 53)

            def _all_open(client, x, y, zs):
                if (x, y) == (92, 95):
                    return {54: "passage", 53: "passage"}
                return {53: "floor"}

            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=_all_open):
                self.assertTrue(daemon._deep_advance(
                    site, {"jobs": {"list": []}}))
            self._close(daemon)

    def test_deep_room_centre_open_but_solid_tiles_remain(self):
        # Live scratch 2026-12-13: the derived room box
        # overlapped the already-dug room, so its centre read
        # open while solid stone remained in the box; reading
        # that as exhausted marched columns across the floor
        # and stone never rose. Solid tiles remain: dig them.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            site = self._s1_deep_site()
            site["deep_stage"] = "deep_room"
            site["deep_room"] = (90, 92, 53, 92, 98, 53)
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=self._s1_classes(
                        "passage", "passage", centre="floor")):
                self.assertFalse(daemon._deep_advance(
                    site, {"jobs": {"list": []}}))
                self.assertEqual(site["deep_stage"], "deep_room")
            self._close(daemon)

    def test_deep_room_no_box_is_exhausted(self):
        # Both stairs dug but no deep room derivable: exhausted,
        # never dig blind.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            site = self._s1_deep_site()
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=self._s1_classes("passage", "passage")), \
                    mock.patch(
                        "dfagent_harness.digging.derive_room_box",
                        return_value=None):
                self.assertTrue(daemon._deep_advance(
                    site, {"jobs": {"list": []}}))
            self._close(daemon)

    def test_no_deep_xy_is_exhausted(self):
        # No deep column tile: exhausted before any column read.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            site = self._s1_deep_site()
            del site["deep_xy"]
            self.assertTrue(daemon._deep_advance(
                site, {"jobs": {"list": []}}))
            self._close(daemon)

    def test_derive_dig_site_advances_deep_without_jobs(self):
        # G4 end to end: two planner ticks with an empty jobs list
        # (the S1 deadlock condition) still move the deep stage
        # past deep_stairs — the second tick proposes the up-stair,
        # not the already-dug down-stair.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(55)
            wagon = {"id": 0, "type": "Wagon", "x1": 94, "y1": 94,
                     "x2": 96, "y2": 96, "z": 55,
                     "center": [95, 95, 55]}
            state = {"buildings": {"list": [wagon]},
                     "units": {"citizens": [{"pos": [95, 95, 55]}]},
                     "jobs": {"list": []}}

            def _classes(client, x, y, zs):
                if (x, y) == (96, 97):
                    # Stair dug, landing open: shallow stage
                    # "room", room centre dug out: deep.
                    return {55: "passage", 54: "passage"}
                if (x, y) == (95, 97) and zs == [54]:
                    # First deep-column candidate: a room floor.
                    return {54: "floor"}
                if (x, y) == (95, 97):
                    # The deep down-stair is dug (passage), the
                    # tile below is still solid stone.
                    return {54: "passage", 53: "stone"}
                return {54: "soil", 53: "soil"}

            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=_classes), \
                    mock.patch(
                        "dfagent_harness.digging.derive_room_box",
                        return_value=(93, 94, 54, 99, 100, 54)):
                site = daemon._derive_dig_site(state)
                self.assertIsNotNone(site)
                self.assertTrue(site.get("deep"))
                self.assertEqual(site.get("deep_stage"),
                                 "deep_upstairs")
                self.assertEqual(tuple(site.get("deep_xy")), (95, 97))
                # Second tick, same classes, still no jobs: the
                # stage holds at deep_upstairs instead of falling
                # back to the dug down-stair.
                site2 = daemon._derive_dig_site(state)
                self.assertIsNotNone(site2)
                self.assertEqual(site2.get("deep_stage"),
                                 "deep_upstairs")
            self._close(daemon)

    def test_no_rectangle_means_exhausted(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(170)
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    return_value={175: "passage", 174: "passage"}), \
                    mock.patch(
                        "dfagent_harness.digging.derive_room_box",
                        return_value=None):
                self.assertIsNone(daemon._derive_dig_site(self._state()))
            self._close(daemon)

    def test_stairs_stage_when_floor(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(170)
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    return_value={175: "floor", 174: "soil"}):
                site = daemon._derive_dig_site(self._state())
            self.assertIsNotNone(site)
            self.assertEqual(site["stage"], "stairs")
            self._close(daemon)

    def test_unreadable_column_defaults_stairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas(170)
            with mock.patch(
                    "dfagent_harness.digging.column_classes_at",
                    side_effect=Exception("no client")):
                site = daemon._derive_dig_site(self._state())
            self.assertIsNotNone(site)
            self.assertEqual(site["stage"], "stairs")
            self._close(daemon)


class RecordSnapshotSurfaceZTests(unittest.TestCase):
    """_record_snapshot (LP-10 follow-up): the tick snapshot passes
    the areas cache's pinned surface_z to assemble() — the HTTP
    route did, the tick snapshot did not, so attention's _where
    got None and the 'on the surface' text was empty in the
    snapshot the planner and the diary feed read."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _areas(self, surface_z=175):
        return {"surface_z": surface_z,
                "areas": [{"kind": "surface",
                           "bbox": {"x0": 0, "y0": 0,
                                    "x1": 192, "y1": 192}}]}

    def _state(self):
        return {"status": {"year_tick": 1000, "year": 127,
                           "season": 0, "fort_name": "Test",
                           "population": 13},
                "units": {"citizens": []},
                "buildings": {"list": []}}

    def _snap(self):
        return {"text": "", "sections": {}, "tokens": 0,
                "wire_tokens": 0, "tick": 1000, "cuts": [],
                "suggestion": "", "cost": {}}

    def test_tick_snapshot_passes_pinned_surface_z(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = mock.Mock()
            daemon.server.spatial_cache.get.return_value = self._areas()
            daemon.poller = None
            daemon.planner = None
            with mock.patch("dfagent_harness.assembler.assemble",
                            return_value=self._snap()) as asm, \
                    mock.patch(
                        "dfagent_harness.assembler.sample_daily_days",
                        return_value=[]):
                daemon._record_snapshot(self._state())
            self.assertEqual(asm.call_args.kwargs["surface_z"], 175)
            self._close(daemon)

    def test_no_server_means_no_surface_z_not_a_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            with mock.patch("dfagent_harness.assembler.assemble",
                            return_value=self._snap()) as asm, \
                    mock.patch(
                        "dfagent_harness.assembler.sample_daily_days",
                        return_value=[]):
                daemon._record_snapshot(self._state())
            self.assertIsNone(asm.call_args.kwargs["surface_z"])
            self._close(daemon)


class RecordSnapshotHistoryEventsTests(unittest.TestCase):
    """P1 (LLM live play): _record_snapshot passes the journal's
    recent decisions and the bus's recent events into assemble()
    — the History/Events sections were dead in production
    because no caller passed them (info-delivery review L1).
    recent_decisions() returns newest-first; the snapshot must
    receive chronological order, because _history renders the
    LAST three (MAX_HISTORY, raised 2 -> 3 on 2026-12-02). A
    journal failure degrades to the old empty sections, never
    to a dead tick."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _state(self):
        return {"status": {"year_tick": 1000, "year": 127,
                           "season": 0, "fort_name": "Test",
                           "population": 13},
                "units": {"citizens": []},
                "buildings": {"list": []}}

    def _snap(self):
        return {"text": "", "sections": {}, "tokens": 0,
                "wire_tokens": 0, "tick": 1000, "cuts": [],
                "suggestion": "", "cost": {}}

    def test_tick_snapshot_passes_decisions_and_events(self):
        # Newest-first, as Journal.recent_decisions returns them.
        newest_first = [
            {"decision": "build a farm plot", "ok": 0,
             "result": "failed: site not free"},
            {"decision": "queue brew x5", "ok": 1, "result": "ok"},
            {"decision": "build a Still", "ok": 1, "result": "ok"},
        ]
        bus_events = [{"type": "report", "severity": "notice",
                       "tick": 100,
                       "data": {"text": "It has started raining."}}]
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            real_journal = daemon.journal
            daemon.journal = mock.Mock()
            daemon.journal.recent_decisions.return_value = \
                list(newest_first)
            daemon._recent_events = list(bus_events)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            try:
                with mock.patch(
                        "dfagent_harness.assembler.assemble",
                        return_value=self._snap()) as asm, \
                        mock.patch(
                            "dfagent_harness.assembler."
                            "sample_daily_days",
                            return_value=[]):
                    daemon._record_snapshot(self._state())
            finally:
                daemon.journal = real_journal
                real_journal.close()
                daemon.store.close()
            kwargs = asm.call_args.kwargs
            # Chronological: oldest first, so _history's LAST-two
            # slice shows the two most recent decisions.
            self.assertEqual(kwargs["decisions"],
                             list(reversed(newest_first)))
            self.assertEqual(kwargs["events"], bus_events)

    def test_journal_failure_leaves_empty_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            real_journal = daemon.journal
            daemon.journal = mock.Mock()
            daemon.journal.recent_decisions.side_effect = \
                Exception("journal down")
            daemon._recent_events = []
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            try:
                with mock.patch(
                        "dfagent_harness.assembler.assemble",
                        return_value=self._snap()) as asm, \
                        mock.patch(
                            "dfagent_harness.assembler."
                            "sample_daily_days",
                            return_value=[]):
                    daemon._record_snapshot(self._state())
            finally:
                daemon.journal = real_journal
                real_journal.close()
                daemon.store.close()
            self.assertIsNone(asm.call_args.kwargs["decisions"])
            self.assertIsNone(asm.call_args.kwargs["events"])


class RecordSnapshotStuckTests(unittest.TestCase):
    """Stuck-job visibility (2026-12-02): _record_snapshot
    passes the diagnoser's currently-stuck jobs into
    assemble() — the Stuck jobs section was dead in production
    because no caller passed them, so the model kept
    re-designating the same gather box (S1 decisions 596/599/
    604/606) while 239 GatherPlants sat unassigned. Same
    previous-tick convention as the Work queue and Blocked:
    the snapshot is recorded BEFORE _diagnose_suspended_jobs
    runs, so the stuck set is the previous tick's. A
    diagnoser failure degrades to the unavailable section,
    never to a dead tick."""

    HERBALISTS = ("Fikod Bâsenlorbam", "Domas Sarveshvucar",
                  "Rigòth Etesdeduk")

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _state(self, tick):
        citizens = []
        for i, name in enumerate(self.HERBALISTS):
            citizens.append({
                "id": 100 + i, "name": name,
                "profession": "Herbalist", "sex": "female",
                "age": 40, "pos": [97, 97, 175], "idle": True,
                "job": None, "mood": None,
                "stress": {"level": 0, "category": 3},
                "counters": {"hunger": 1000, "thirst": 1000,
                             "sleepiness": 1000},
                "needs": [], "skills": [], "labors": ["HERBALIST"],
                "wounds": []})
        return {"status": {"year_tick": tick, "year": 125,
                           "season": 0, "fort_name": "Test",
                           "population": 3},
                "units": {"citizens": citizens},
                "buildings": {"list": []},
                "jobs": {"list": [
                    {"type": "GatherPlants", "id": job_id,
                     "pos": [70, 70, 55]}
                    for job_id in range(3300, 3306)],
                    "manager_orders": []}}

    def _snap(self):
        return {"text": "", "sections": {}, "tokens": 0,
                "wire_tokens": 0, "tick": 1000, "cuts": [],
                "suggestion": "", "cost": {}}

    def test_tick_snapshot_passes_stuck_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            # Live-grounded ticks: jobs 3300-3305 first seen
            # tick 138205, flagged tick 148119 at 9914 ticks
            # pending with three herbalists idle.
            daemon._suspended_jobs.observe(self._state(138205))
            daemon._suspended_jobs.observe(self._state(148119))
            try:
                with mock.patch(
                        "dfagent_harness.assembler.assemble",
                        return_value=self._snap()) as asm, \
                        mock.patch(
                            "dfagent_harness.assembler."
                            "sample_daily_days",
                            return_value=[]):
                    daemon._record_snapshot(self._state(148119))
            finally:
                daemon.journal.close()
                daemon.store.close()
            stuck = asm.call_args.kwargs["stuck"]
            self.assertEqual(len(stuck), 6)
            # stuck-brew-jobs: three herbalists idle and no probe
            # ran, so the cause is unknown — the old not_taken
            # was a guess, and a guess is not a verdict.
            self.assertTrue(all(d["cause"] == "unknown"
                                for d in stuck))
            self.assertTrue(all(d["pending_ticks"] == 9914
                                for d in stuck))
            self.assertEqual(
                sorted(d["job_id"] for d in stuck),
                [3300, 3301, 3302, 3303, 3304, 3305])

    def test_diagnoser_failure_leaves_unavailable_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            daemon._suspended_jobs = mock.Mock()
            daemon._suspended_jobs.stuck_now.side_effect = \
                Exception("diagnoser down")
            try:
                with mock.patch(
                        "dfagent_harness.assembler.assemble",
                        return_value=self._snap()) as asm, \
                        mock.patch(
                            "dfagent_harness.assembler."
                            "sample_daily_days",
                            return_value=[]):
                    daemon._record_snapshot(self._state(148119))
            finally:
                daemon.journal.close()
                daemon.store.close()
            self.assertIsNone(asm.call_args.kwargs["stuck"])


class DiaryCatchUpWiringTests(unittest.TestCase):
    """LP-8 wiring: _record_snapshot loops over every ended day
    from sample_daily_days (oldest first), deriving each day's
    year-local start and year from its absolute start, merging
    fresh stocks only for the most recent ended day, and
    isolating one day's failure from the later days."""

    def _daemon(self, tmp):
        cfg = DaemonConfig()
        return Daemon(config=cfg, state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _state(self, year_tick=2400):
        # Live status is year-LOCAL: absolute 405600 is year 1,
        # year_tick 2400. The canned days below are absolute.
        return {"status": {"year_tick": year_tick, "year": 1,
                           "season": 0, "fort_name": "Test",
                           "population": 1},
                "units": {"citizens": []},
                "buildings": {"list": []},
                "stocks": {"drink_units": 26, "food_units": 19,
                           "wood_units": 85, "stone_units": 0}}

    def _snap(self):
        return {"text": "", "sections": {}, "tokens": 0,
                "wire_tokens": 0, "tick": 405600, "cuts": [],
                "suggestion": "", "cost": {}}

    def _drive(self, daemon, days, writable_side=None,
               write_side=None, year_tick=2400):
        """Run one _record_snapshot with canned sample_daily_days
        output; returns (build, writable, merge, write) mocks."""
        build = mock.Mock(
            side_effect=lambda *a, **k: {"summary": {}})
        writable = mock.Mock(
            side_effect=writable_side) \
            if writable_side is not None else mock.Mock(
                return_value=(True, "ok"))
        merge = mock.Mock()
        write = mock.Mock(side_effect=write_side) \
            if write_side is not None else mock.Mock()
        with mock.patch("dfagent_harness.assembler.assemble",
                        return_value=self._snap()), \
                mock.patch(
                    "dfagent_harness.assembler.sample_daily_days",
                    return_value=days), \
                mock.patch("dfagent_harness.diary.build_diary_feed",
                           build), \
                mock.patch("dfagent_harness.diary.feed_is_writable",
                           writable), \
                mock.patch(
                    "dfagent_harness.diary.merge_driver_record",
                    merge), \
                mock.patch("dfagent_harness.diary.write_ai_entry",
                           write), \
                mock.patch(
                    "dfagent_harness.freeinference."
                    "FreeInferenceClient",
                    return_value=mock.Mock()):
            daemon._record_snapshot(self._state(year_tick))
            # LP-18: writes land on the async worker; drain
            # inside the mock context so assertions see them.
            assert daemon._diary_drain(timeout=10)
        return build, writable, merge, write

    def _events(self, daemon):
        return [(e["kind"], e["detail"])
                for e in daemon.journal.recent_events()]

    def test_catch_up_writes_each_ended_day_oldest_first(self):
        # Absolute starts crossing the year boundary: 402000 is
        # year 0 (year_tick 402000), 403200 is year 1 day 0,
        # 404400 is year 1 day 1; 405600 is the current day.
        # The diary also owes the day before the first newly
        # sampled day (400800, year 0) — it ended before this
        # call's window and was sampled in a previous call.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            build, _, _, write = self._drive(
                daemon, [402000, 403200, 404400, 405600])
            self.assertEqual(
                [c.args[2] for c in build.call_args_list],
                [400800, 402000, 0, 1200])
            self.assertEqual(
                [c.args[4] for c in build.call_args_list],
                [0, 0, 1, 1])
            self.assertEqual(write.call_count, 4)
            self._close(daemon)

    def test_steady_state_single_boundary_writes_previous_day(self):
        # The regression the first wiring missed: in steady state
        # one call samples exactly one new day (the current one),
        # so days[:-1] is empty — without the pre-day the diary
        # would never write at all. A single-day list must still
        # write the day that just ended.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            build, _, _, write = self._drive(daemon, [403200])
            self.assertEqual(
                [c.args[2] for c in build.call_args_list], [402000])
            self.assertEqual(
                [c.args[4] for c in build.call_args_list], [0])
            self.assertEqual(write.call_count, 1)
            self._close(daemon)

    def test_fresh_stocks_merged_only_for_last_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            feeds = []

            def _feed(*args, **kwargs):
                feed = {"summary": {}}
                feeds.append(feed)
                return feed

            with mock.patch("dfagent_harness.assembler.assemble",
                            return_value=self._snap()), \
                    mock.patch(
                        "dfagent_harness.assembler.sample_daily_days",
                        return_value=[402000, 403200, 404400,
                                      405600]), \
                    mock.patch("dfagent_harness.diary.build_diary_feed",
                               side_effect=_feed), \
                    mock.patch(
                        "dfagent_harness.diary.feed_is_writable",
                        return_value=(True, "ok")), \
                    mock.patch(
                        "dfagent_harness.diary.merge_driver_record",
                        ) as merge, \
                    mock.patch("dfagent_harness.diary.write_ai_entry"), \
                    mock.patch(
                        "dfagent_harness.freeinference."
                        "FreeInferenceClient",
                        return_value=mock.Mock()):
                daemon._record_snapshot(self._state())
                assert daemon._diary_drain(timeout=10)
            self.assertEqual(len(feeds), 4)
            self.assertEqual(merge.call_count, 1)
            # The merge went to the LAST day's feed summary only.
            self.assertIs(merge.call_args.args[0],
                          feeds[-1]["summary"])
            self.assertEqual(
                merge.call_args.kwargs["stocks_end"]["drink"], 26)
            self._close(daemon)

    def test_year_boundary_landing_in_day_zero_still_writes(self):
        # LP-8: a tick spanning the year boundary lands at
        # year_tick < 1200 (day 0 of the new year). The old
        # ``tick >= TICKS_PER_DAY`` gate sampled the days but
        # wrote nothing — no entry, no gap marker — and the
        # ended days never reappeared. Ended days must write.
        for year_tick in (0, 100, 1199):
            with self.subTest(year_tick=year_tick), \
                    tempfile.TemporaryDirectory() as tmp:
                daemon = self._daemon(tmp)
                daemon.server = None
                daemon.poller = None
                daemon.planner = None
                build, _, _, write = self._drive(
                    daemon, [402000, 403200],
                    year_tick=year_tick)
                self.assertEqual(
                    [c.args[2] for c in build.call_args_list],
                    [400800, 402000])
                self.assertEqual(write.call_count, 2)
                self._close(daemon)

    def test_malformed_year_tick_still_writes_ended_days(self):
        # days (absolute, clock-validated by sample_daily_days)
        # is the gate; a malformed year-local tick in the state
        # must not silently drop the ended days either.
        for year_tick in (None, "x", True, 1.5):
            with self.subTest(year_tick=year_tick), \
                    tempfile.TemporaryDirectory() as tmp:
                daemon = self._daemon(tmp)
                daemon.server = None
                daemon.poller = None
                daemon.planner = None
                build, _, _, write = self._drive(
                    daemon, [402000, 403200],
                    year_tick=year_tick)
                self.assertEqual(build.call_count, 2)
                self.assertEqual(write.call_count, 2)
                self._close(daemon)

    def test_day_zero_start_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            build, _, _, write = self._drive(daemon, [0, 1200, 2400])
            self.assertEqual(
                [c.args[2] for c in build.call_args_list], [1200])
            self.assertEqual(
                [c.args[4] for c in build.call_args_list], [0])
            self.assertEqual(write.call_count, 1)
            self._close(daemon)

    def test_one_day_failure_does_not_kill_later_days(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            build, _, _, write = self._drive(
                daemon, [402000, 403200, 404400, 405600],
                write_side=[Exception("boom"), None, None, None])
            self.assertEqual(build.call_count, 4)
            self.assertEqual(write.call_count, 4)
            failed = [d for k, d in self._events(daemon)
                      if k == "diary_error"
                      and "diary write failed" in d]
            self.assertEqual(len(failed), 1)
            self.assertIn("boom", failed[0])
            self._close(daemon)

    def test_unwritable_day_skipped_not_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            _, _, _, write = self._drive(
                daemon, [402000, 403200, 404400, 405600],
                writable_side=[(False, "feed too thin or stale"),
                               (True, "ok"), (True, "ok"),
                               (True, "ok")])
            self.assertEqual(write.call_count, 3)
            skipped = [d for k, d in self._events(daemon)
                       if k == "diary_error"
                       and "diary write skipped" in d]
            self.assertEqual(len(skipped), 1)
            self._close(daemon)


class TestDiaryEnabledKillSwitch(unittest.TestCase):
    """Diary kill-switch (Mikey 2026-11-30): config
    diary_enabled=False skips the whole _record_snapshot diary
    block — no feed build, no model call, no gap marker, no
    diary_error rows from the diary path — while the rest of
    the tick (snapshot/history/events wiring) runs on. True
    (the default) writes as before."""

    def _daemon(self, tmp, **cfg_kw):
        cfg = DaemonConfig(**cfg_kw)
        daemon = Daemon(config=cfg, state_dir=Path(tmp))
        daemon.server = None
        daemon.poller = None
        daemon.planner = None
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _state(self, year_tick=2400):
        return {"status": {"year_tick": year_tick, "year": 1,
                           "season": 0, "fort_name": "Test",
                           "population": 1},
                "units": {"citizens": []},
                "buildings": {"list": []},
                "stocks": {"drink_units": 26, "food_units": 19,
                           "wood_units": 85, "stone_units": 0}}

    def _snap(self):
        return {"text": "", "sections": {}, "tokens": 0,
                "wire_tokens": 0, "tick": 405600, "cuts": [],
                "suggestion": "", "cost": {}}

    def _diary_mocks(self):
        """Every diary touch as a tripwire: if the block runs
        at all with the flag off, the AssertionError is caught
        by the per-day handler and journaled as diary_error —
        so both the call assertion and the diary_error
        assertion below fail, with the raising site named."""
        def _tripwire(*args, **kwargs):
            raise AssertionError(
                "diary path must not run with diary_enabled=False")
        names = ("build_diary_feed", "feed_is_writable",
                 "merge_driver_record", "write_ai_entry",
                 "write_gap_marker", "write_failure_marker",
                 "failure_reason", "feed_gap_detail")
        patches = [mock.patch(
            f"dfagent_harness.diary.{name}",
            side_effect=_tripwire) for name in names]
        patches.append(mock.patch(
            "dfagent_harness.freeinference.FreeInferenceClient",
            side_effect=_tripwire))
        return patches

    def _events(self, daemon):
        return [(e["kind"], e["detail"])
                for e in daemon.journal.recent_events()]

    def test_config_round_trip(self):
        cfg = DaemonConfig.from_dict({"diary_enabled": False})
        self.assertFalse(cfg.diary_enabled)
        self.assertTrue(DaemonConfig().diary_enabled)
        self.assertFalse(
            DaemonConfig(diary_enabled=False).to_dict()
            ["diary_enabled"])
        self.assertTrue(DaemonConfig().to_dict()["diary_enabled"])
        # Unknown fields are still ignored, not an error.
        cfg = DaemonConfig.from_dict(
            {"diary_enabled": False, "bogus_field": 1})
        self.assertFalse(cfg.diary_enabled)
        self.assertFalse(hasattr(cfg, "bogus_field"))
        with tempfile.TemporaryDirectory() as tmp:
            save_config(Path(tmp), cfg)
            self.assertFalse(
                load_config(Path(tmp)).diary_enabled)

    def test_flag_off_skips_whole_diary_block(self):
        # Steady state: one new day sampled, so the day that
        # just ended is due a write — with the flag on.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, diary_enabled=False)
            patches = self._diary_mocks()
            with mock.patch("dfagent_harness.assembler.assemble",
                            return_value=self._snap()), \
                    mock.patch(
                        "dfagent_harness.assembler."
                        "sample_daily_days",
                        return_value=[403200]), \
                    contextlib.ExitStack() as stack:
                mocks = [stack.enter_context(p)
                         for p in patches]
                daemon._record_snapshot(self._state())
            for m in mocks:
                m.assert_not_called()
            diary_errors = [d for k, d in self._events(daemon)
                            if k == "diary_error"]
            self.assertEqual(diary_errors, [])
            # No diary.md was created in the state dir.
            self.assertFalse((Path(tmp) / "diary.md").exists())
            # The rest of the tick still ran: the snapshot
            # event is journaled.
            kinds = [k for k, _ in self._events(daemon)]
            self.assertIn("snapshot", kinds)
            self._close(daemon)

    def test_flag_off_skips_catch_up_days_too(self):
        # A catch-up crossing several boundaries must skip
        # every ended day, not just the first.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, diary_enabled=False)
            patches = self._diary_mocks()
            with mock.patch("dfagent_harness.assembler.assemble",
                            return_value=self._snap()), \
                    mock.patch(
                        "dfagent_harness.assembler."
                        "sample_daily_days",
                        return_value=[402000, 403200, 404400,
                                      405600]), \
                    contextlib.ExitStack() as stack:
                mocks = [stack.enter_context(p)
                         for p in patches]
                daemon._record_snapshot(self._state())
            for m in mocks:
                m.assert_not_called()
            diary_errors = [d for k, d in self._events(daemon)
                            if k == "diary_error"]
            self.assertEqual(diary_errors, [])
            self.assertFalse((Path(tmp) / "diary.md").exists())
            self._close(daemon)

    def test_flag_on_writes_as_before(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, diary_enabled=True)
            with mock.patch("dfagent_harness.assembler.assemble",
                            return_value=self._snap()), \
                    mock.patch(
                        "dfagent_harness.assembler."
                        "sample_daily_days",
                        return_value=[403200]), \
                    mock.patch(
                        "dfagent_harness.diary.build_diary_feed",
                        return_value={"summary": {}}), \
                    mock.patch(
                        "dfagent_harness.diary.feed_is_writable",
                        return_value=(True, "ok")), \
                    mock.patch(
                        "dfagent_harness.diary."
                        "merge_driver_record"), \
                    mock.patch(
                        "dfagent_harness.diary.write_ai_entry"
                        ) as write, \
                    mock.patch(
                        "dfagent_harness.freeinference."
                        "FreeInferenceClient",
                        return_value=mock.Mock()) as client:
                daemon._record_snapshot(self._state())
                assert daemon._diary_drain(timeout=10)
            self.assertEqual(write.call_count, 1)
            self.assertEqual(client.call_count, 1)
            self._close(daemon)


class TestDiaryFailureGapMarker(unittest.TestCase):
    """A failed diary day leaves a dated gap marker (R3-P2-1):
    the model write failing and the feed build failing both
    mark the day instead of leaving it silently absent. The
    marker never overwrites an entry the day already has."""

    def _daemon(self, tmp, **cfg_kw):
        cfg = DaemonConfig(**cfg_kw)
        daemon = Daemon(config=cfg, state_dir=Path(tmp))
        daemon.server = None
        daemon.poller = None
        daemon.planner = None
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _state(self, year_tick=2400):
        return {"status": {"year_tick": year_tick, "year": 1,
                           "season": 0, "fort_name": "Test",
                           "population": 1},
                "units": {"citizens": []},
                "buildings": {"list": []},
                "stocks": {"drink_units": 26, "food_units": 19,
                           "wood_units": 85, "stone_units": 0}}

    def _snap(self):
        return {"text": "", "sections": {}, "tokens": 0,
                "wire_tokens": 0, "tick": 405600, "cuts": [],
                "suggestion": "", "cost": {}}

    def _events(self, daemon):
        return [(e["kind"], e["detail"])
                for e in daemon.journal.recent_events()]

    def _drive(self, daemon, feed_side=None, write_side=None):
        """One _record_snapshot ending day 0-12-28: the sampled
        day is 403200, so the ended day is absolute tick 402000
        (year-local 402000, year 0)."""
        feed = {"summary": {"date": "0-12-28",
                            "date_words": "28th of Obsidian, 0",
                            "fort_name": "Test"}}
        patches = [
            mock.patch("dfagent_harness.assembler.assemble",
                       return_value=self._snap()),
            mock.patch(
                "dfagent_harness.assembler.sample_daily_days",
                return_value=[403200]),
            mock.patch("dfagent_harness.diary.feed_is_writable",
                       return_value=(True, "ok")),
            mock.patch("dfagent_harness.diary.merge_driver_record"),
            mock.patch(
                "dfagent_harness.freeinference.FreeInferenceClient",
                return_value=mock.Mock()),
        ]
        if feed_side is not None:
            patches.append(mock.patch(
                "dfagent_harness.diary.build_diary_feed",
                side_effect=feed_side))
        else:
            patches.append(mock.patch(
                "dfagent_harness.diary.build_diary_feed",
                return_value=feed))
        if write_side is not None:
            patches.append(mock.patch(
                "dfagent_harness.diary.write_ai_entry",
                side_effect=write_side))
        else:
            patches.append(mock.patch(
                "dfagent_harness.diary.write_ai_entry"))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            daemon._record_snapshot(self._state())
            # LP-18: the failure marker lands on the async
            # worker; drain inside the mock context.
            assert daemon._diary_drain(timeout=10)

    def test_model_failure_writes_dated_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, diary_enabled=True)
            self._drive(daemon,
                        write_side=RuntimeError("model down"))
            text = (Path(tmp) / "diary.md").read_text()
            self.assertIn("## 0-12-28 — 28th of Obsidian, 0", text)
            self.assertIn("GAP — no diary entry for this day:",
                          text)
            self.assertIn("the diary writer failed: model down",
                          text)
            self.assertEqual(text.count("## 0-12-28"), 1)
            errors = [d for k, d in self._events(daemon)
                      if k == "diary_error"]
            self.assertTrue(any("model down" in d for d in errors))
            self._close(daemon)

    def test_feed_build_failure_writes_dated_marker(self):
        # No feed, so no summary: the marker is dated from the
        # day's own tick (LP-15's "tuple index out of range"
        # is the shape that used to leave the day silent).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, diary_enabled=True)
            self._drive(
                daemon,
                feed_side=IndexError("tuple index out of range"))
            text = (Path(tmp) / "diary.md").read_text()
            self.assertIn("## 0-12-28 — 28th of Obsidian, 0", text)
            self.assertIn("the day's feed could not be built: "
                          "tuple index out of range", text)
            self.assertEqual(text.count("## 0-12-28"), 1)
            self._close(daemon)

    def test_failure_after_entry_landed_keeps_entry(self):
        # The pre-seeded entry stands in for one the writer
        # landed before failing (e.g. the HTML render raising
        # after the markdown write): the marker must not
        # replace it.
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "diary.md").write_text(
                "# Diary of Test\n\n"
                "## 0-12-28 — 28th of Obsidian, 0\n\n"
                "A real entry.\n")
            daemon = self._daemon(tmp, diary_enabled=True)
            self._drive(daemon,
                        write_side=RuntimeError("render failed"))
            text = (Path(tmp) / "diary.md").read_text()
            self.assertIn("A real entry.", text)
            self.assertNotIn("GAP —", text)
            self._close(daemon)

    def test_existing_marker_stands(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "diary.md").write_text(
                "# Diary of Test\n\n"
                "## 0-12-28 — 28th of Obsidian, 0\n\n"
                "GAP — no diary entry for this day: the feed held "
                "nothing true to write from, so nothing was "
                "invented.\n")
            daemon = self._daemon(tmp, diary_enabled=True)
            self._drive(daemon,
                        write_side=RuntimeError("model down"))
            text = (Path(tmp) / "diary.md").read_text()
            self.assertIn("the feed held nothing true", text)
            self.assertNotIn("model down", text)
            self.assertEqual(text.count("## 0-12-28"), 1)
            self._close(daemon)


class DiaryAsyncTests(unittest.TestCase):
    """LP-18 diary fully async: the tick only enqueues, one FIFO
    worker owns the model call. A slow writer blocks neither
    enqueue nor daemon stop; failures journal + mark; dated
    jobs persist to diary-pending/ and recover on next start;
    duplicates never write twice; order is enqueue order."""

    def _daemon(self, tmp, **cfg_kw):
        daemon = Daemon(config=DaemonConfig(**cfg_kw),
                        state_dir=Path(tmp))
        daemon.server = None
        daemon.poller = None
        daemon.planner = None
        return daemon

    def _close(self, daemon):
        daemon._stop_diary_worker()
        daemon.journal.close()
        daemon.store.close()

    def _feed(self, date):
        return {"summary": {"date": date,
                            "date_words": f"words {date}",
                            "fort_name": "Test"}}

    def _events(self, daemon):
        return [(e["kind"], e["detail"])
                for e in daemon.journal.recent_events()]

    def _mocks(self, write_side=None):
        write = mock.Mock(side_effect=write_side) \
            if write_side is not None else mock.Mock()
        patches = [
            mock.patch(
                "dfagent_harness.freeinference.FreeInferenceClient",
                return_value=mock.Mock()),
            mock.patch("dfagent_harness.diary.write_ai_entry",
                       write),
        ]
        return write, patches

    def test_slow_writer_never_blocks_enqueue_or_stop(self):
        # The streaming-runaway shape: writer wedged until
        # released. Enqueue returns at once, stop() returns at
        # once, the day stays persisted, and releasing the
        # writer still lands it exactly once.
        release = threading.Event()
        started = threading.Event()

        def slow_write(*a, **k):
            started.set()
            release.wait(timeout=30)

        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = None
            write, patches = self._mocks(slow_write)
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                t0 = time.monotonic()
                self.assertTrue(daemon._enqueue_diary_entry(
                    self._feed("125-04-01")))
                self.assertLess(time.monotonic() - t0, 2.0)
                self.assertTrue(started.wait(timeout=10))
                # Persisted while in flight.
                self.assertTrue(
                    (Path(tmp) / "diary-pending"
                     / "125-04-01.json").exists())
                t0 = time.monotonic()
                daemon.stop()
                self.assertLess(time.monotonic() - t0, 5.0)
                release.set()
                self.assertTrue(daemon._diary_drain(timeout=10))
            self.assertEqual(write.call_count, 1)
            self.assertFalse(
                (Path(tmp) / "diary-pending"
                 / "125-04-01.json").exists())
            # journal is closed by stop(); read it back raw.
            import sqlite3
            rows = list(sqlite3.connect(
                str(Path(tmp) / "journal.db")).execute(
                    "SELECT kind, detail FROM daemon_events"))
            self.assertTrue(any(
                k == "diary_pending" and "outstanding" in d
                for k, d in rows))
            self.assertIn("daemon_stopped", [k for k, _ in rows])

    def test_fifo_order_and_no_duplicates(self):
        order = []
        release = threading.Event()

        def write(client, feed, state_dir):
            if not order:
                release.wait(timeout=30)
            order.append(feed["summary"]["date"])

        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            _w, patches = self._mocks(write)
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                for date in ("125-04-01", "125-04-02",
                             "125-04-03"):
                    self.assertTrue(
                        daemon._enqueue_diary_entry(
                            self._feed(date)))
                # Duplicate of a queued/in-flight date: dropped,
                # journaled, never a second write.
                self.assertFalse(daemon._enqueue_diary_entry(
                    self._feed("125-04-02")))
                release.set()
                self.assertTrue(daemon._diary_drain(timeout=10))
            self.assertEqual(
                order,
                ["125-04-01", "125-04-02", "125-04-03"])
            dups = [d for k, d in self._events(daemon)
                    if "duplicate enqueue dropped" in d]
            self.assertEqual(len(dups), 1)
            self.assertEqual(
                list((Path(tmp) / "diary-pending").glob("*.json")),
                [])
            self._close(daemon)

    def test_failing_writer_journals_marks_and_continues(self):
        calls = []

        def write(client, feed, state_dir):
            calls.append(feed["summary"]["date"])
            if feed["summary"]["date"] == "125-04-01":
                raise RuntimeError("model down")

        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            _w, patches = self._mocks(write)
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                daemon._enqueue_diary_entry(
                    self._feed("125-04-01"))
                daemon._enqueue_diary_entry(
                    self._feed("125-04-02"))
                self.assertTrue(daemon._diary_drain(timeout=10))
            # The failure did not kill the queue: day 2 wrote.
            self.assertEqual(calls, ["125-04-01", "125-04-02"])
            text = (Path(tmp) / "diary.md").read_text()
            self.assertIn("## 125-04-01", text)
            self.assertIn("GAP — no diary entry", text)
            self.assertIn("the diary writer failed: model down",
                          text)
            errors = [d for k, d in self._events(daemon)
                      if k == "diary_error"
                      and "diary write failed" in d]
            self.assertEqual(len(errors), 1)
            self.assertIn("model down", errors[0])
            # Marker landed, so no pending file remains.
            self.assertEqual(
                list((Path(tmp) / "diary-pending").glob("*.json")),
                [])
            self._close(daemon)

    def test_marker_failure_keeps_pending_for_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            _w, patches = self._mocks(
                mock.Mock(side_effect=RuntimeError("model down")))
            patches.append(mock.patch(
                "dfagent_harness.diary.write_failure_marker",
                side_effect=OSError("disk full")))
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                daemon._enqueue_diary_entry(
                    self._feed("125-04-01"))
                self.assertTrue(daemon._diary_drain(timeout=10))
            self.assertTrue(
                (Path(tmp) / "diary-pending"
                 / "125-04-01.json").exists())
            errors = [d for k, d in self._events(daemon)
                      if "gap marker write failed" in d]
            self.assertEqual(len(errors), 1)
            self._close(daemon)

    def test_pending_recovers_on_next_daemon_oldest_first(self):
        # Simulate stop/crash mid-queue: persist two days with
        # no worker run, then a fresh daemon on the same state
        # dir recovers them in date order.
        with tempfile.TemporaryDirectory() as tmp:
            first = self._daemon(tmp)
            first._stop_diary_worker()
            # Enqueue while stopping: persisted, not written.
            self.assertTrue(first._enqueue_diary_entry(
                self._feed("125-04-02")))
            self.assertTrue(first._enqueue_diary_entry(
                self._feed("125-04-01")))
            first.journal.close()
            first.store.close()

            second = self._daemon(tmp)
            order = []

            def write(client, feed, state_dir):
                order.append(feed["summary"]["date"])

            _w, patches = self._mocks(write)
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                self.assertEqual(
                    second._recover_diary_pending(), 2)
                self.assertTrue(second._diary_drain(timeout=10))
            self.assertEqual(order, ["125-04-01", "125-04-02"])
            recovered = [d for k, d in self._events(second)
                         if k == "diary_recovered"]
            self.assertEqual(len(recovered), 2)
            self.assertEqual(
                list((Path(tmp) / "diary-pending").glob("*.json")),
                [])
            self._close(second)

    def test_recovery_skipped_when_disabled_or_external(self):
        # diary_enabled=false live / external writer: pending
        # files are left untouched, nothing writes.
        for cfg in ({"diary_enabled": False},
                    {"diary_writer": "external"}):
            with tempfile.TemporaryDirectory() as tmp:
                pending = Path(tmp) / "diary-pending"
                pending.mkdir()
                (pending / "125-04-01.json").write_text(
                    json.dumps({"date": "125-04-01",
                                "feed": self._feed("125-04-01")}))
                daemon = self._daemon(tmp, **cfg)
                write, patches = self._mocks()
                with contextlib.ExitStack() as stack:
                    for p in patches:
                        stack.enter_context(p)
                    self.assertEqual(
                        daemon._recover_diary_pending(), 0)
                    self.assertTrue(
                        daemon._diary_drain(timeout=10))
                write.assert_not_called()
                self.assertTrue(
                    (pending / "125-04-01.json").exists())
                self._close(daemon)

    def test_recovery_voids_future_and_quarantines_corrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            pending = Path(tmp) / "diary-pending"
            pending.mkdir()
            (pending / "125-04-05.json").write_text(json.dumps(
                {"date": "125-04-05",
                 "feed": self._feed("125-04-05")}))
            (pending / "125-04-01.json").write_text("{corrupt")
            daemon = self._daemon(tmp)
            daemon._diary_void_after = "125-04-03"
            write, patches = self._mocks()
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                self.assertEqual(
                    daemon._recover_diary_pending(), 0)
                self.assertTrue(daemon._diary_drain(timeout=10))
            write.assert_not_called()
            self.assertFalse((pending / "125-04-05.json").exists())
            self.assertTrue(
                (pending / "125-04-01.json.bad").exists())
            details = [d for _k, d in self._events(daemon)]
            self.assertTrue(any("voided" in d for d in details))
            self.assertTrue(
                any("unreadable" in d for d in details))
            self._close(daemon)

    def test_rewind_voids_queued_day_before_write(self):
        release = threading.Event()
        written = []

        def write(client, feed, state_dir):
            release.wait(timeout=30)
            written.append(feed["summary"]["date"])

        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            _w, patches = self._mocks(write)
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                daemon._enqueue_diary_entry(
                    self._feed("125-04-01"))
                daemon._enqueue_diary_entry(
                    self._feed("125-04-05"))
                # Rewind proved while day 1 is in flight.
                daemon._diary_void_after = "125-04-03"
                release.set()
                self.assertTrue(daemon._diary_drain(timeout=10))
            self.assertEqual(written, ["125-04-01"])
            self.assertEqual(
                list((Path(tmp) / "diary-pending").glob("*.json")),
                [])
            self.assertTrue(any(
                "voided" in d for _k, d in self._events(daemon)))
            self._close(daemon)

    def test_slow_writer_journals_warning(self):
        release = threading.Event()

        def write(client, feed, state_dir):
            release.wait(timeout=30)

        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._DIARY_SLOW_WARN_S = 0.05
            _w, patches = self._mocks(write)
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                daemon._enqueue_diary_entry(
                    self._feed("125-04-01"))
                deadline = time.monotonic() + 10
                warned = []
                while time.monotonic() < deadline:
                    warned = [d for k, d in self._events(daemon)
                              if "still running" in d]
                    if warned:
                        break
                    time.sleep(0.02)
                release.set()
                self.assertTrue(daemon._diary_drain(timeout=10))
            self.assertEqual(len(warned), 1)
            self._close(daemon)


    def test_deferred_recovery_waits_for_rewind_proof(self):
        # Start could not read the fort clock: pending days
        # must not write until a tick's rewind check proves
        # the fort date (a void future day would resurrect).
        with tempfile.TemporaryDirectory() as tmp:
            pending = Path(tmp) / "diary-pending"
            pending.mkdir()
            (pending / "125-04-01.json").write_text(json.dumps(
                {"date": "125-04-01",
                 "feed": self._feed("125-04-01")}))
            daemon = self._daemon(tmp)
            daemon._diary_recovery_deferred = True
            write, patches = self._mocks()
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                # Malformed clock proves nothing: still deferred.
                self.assertIsNone(
                    daemon._check_rewind_from_status({}))
                self.assertTrue(daemon._diary_recovery_deferred)
                write.assert_not_called()
                # Valid clock (125-04-03): recovery fires.
                daemon._check_rewind_from_status(
                    {"year": 125, "year_tick": 103200})
                self.assertFalse(daemon._diary_recovery_deferred)
                self.assertTrue(daemon._diary_drain(timeout=10))
            self.assertEqual(write.call_count, 1)
            self.assertFalse((pending / "125-04-01.json").exists())
            self._close(daemon)

    def test_persisted_feed_round_trips_exactly(self):
        # Recovery writes from the JSON-persisted feed, so the
        # persisted form must carry the feed losslessly for
        # JSON-shaped feeds (what build_diary_feed returns).
        feed = self._feed("125-04-01")
        feed["dwarves"] = [{"unit_id": 7, "name": "Urist",
                            "changes": [{"kind": "mood",
                                         "from": 1, "to": 2}]}]
        feed["summary"]["stocks_end"] = {"drink": 26}
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._stop_diary_worker()
            daemon._enqueue_diary_entry(feed)
            payload = json.loads(
                (Path(tmp) / "diary-pending"
                 / "125-04-01.json").read_text())
            self.assertEqual(payload["feed"], feed)
            self._close(daemon)

class TickTimingTests(unittest.TestCase):
    """R2-8 tick timing: the "tick done" line carries the
    end-to-end tick time and the daemon RSS, and an unreadable
    RSS stat degrades to a placeholder, never a crash."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.client = object()
        daemon.poller = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _drive_tick(self, daemon, calls, sleep_s=0.0):
        """Run one full _planner_tick with every external touch
        stubbed (no game, no RPC): focus probe, paused collect,
        trading/snapshot/site/diagnosis/sweep/goals/quicksave
        helpers, and the final unpause check. ``calls`` records
        each planner.tick invocation."""
        import dfagent_harness.daemon as daemon_mod

        class _FakePlanner:
            ticks = 3

            def tick(self, *args, **kwargs):
                calls.append(1)
                return [{"ok": True}, {"ok": False}]

        daemon.planner = _FakePlanner()
        daemon._compute_trading = lambda state: {}
        daemon._record_snapshot = lambda state: None
        daemon._manager_present = lambda: True
        daemon._derive_sites = lambda state: []
        daemon._derive_dig_site = lambda state: None
        daemon._derive_gather_box = lambda state: None
        daemon._diagnose_suspended_jobs = lambda state, recent_events=None: None
        daemon._sweep_traps = lambda state: None
        daemon._check_goals = lambda state: None
        daemon._quicksave_if_due = lambda: None
        state = {"status": {"year_tick": 214190}}

        def fake_paused_read(client, fn, restore=False):
            if sleep_s:
                time.sleep(sleep_s)
            return state

        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True,
                              "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.ui.fort_loaded",
                           return_value=True), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=fake_paused_read), \
                mock.patch.object(daemon_mod, "get_paused",
                                  return_value=False):
            daemon._planner_tick()

    def test_rss_mb_reads_live_value(self):
        rss = _rss_mb()
        self.assertIsInstance(rss, int)
        self.assertGreater(rss, 0)

    def test_rss_mb_missing_file_returns_none(self):
        self.assertIsNone(_rss_mb("/proc/self/status-nope"))

    def test_rss_mb_malformed_status_returns_none(self):
        # Malformed-input rule: a stat with no VmRSS line, a
        # bare VmRSS line, or a non-numeric value degrades to
        # None — asserted here, not silently passed. An open
        # failure degrades the same way.
        cases = ["Name:\ttest\n",
                 "VmRSS:\n",
                 "VmRSS:\tnope kB\n"]
        for text in cases:
            with mock.patch("builtins.open",
                            mock.mock_open(read_data=text)):
                self.assertIsNone(_rss_mb(), text)
        with mock.patch("builtins.open",
                        side_effect=OSError("no proc")):
            self.assertIsNone(_rss_mb())

    def test_tick_done_line_carries_ms_and_rss(self):
        # A 0.1 s collect must show up in the logged duration:
        # the timer spans the collect, not just the print.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            calls = []
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self._drive_tick(daemon, calls, sleep_s=0.1)
            line = out.getvalue()
            self.assertEqual(len(calls), 1)
            match = re.search(
                r"dfh planner: tick 3 done: 2 decision\(s\), 1 ok, "
                r"game tick 214190, (\d+)ms, rss (\d+)MB",
                line)
            self.assertIsNotNone(match, line)
            self.assertGreaterEqual(int(match.group(1)), 90)
            self.assertGreater(int(match.group(2)), 0)
            self._close(daemon)

    def test_tick_done_line_degrades_when_rss_unreadable(self):
        # An unreadable RSS stat must not raise and must not
        # change the tick outcome: planner.tick still runs once
        # and the done line still prints, with "?MB" in place
        # of the figure.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            calls = []
            out = io.StringIO()
            with mock.patch("dfagent_harness.daemon._rss_mb",
                            return_value=None):
                with contextlib.redirect_stdout(out):
                    self._drive_tick(daemon, calls)
            self.assertEqual(len(calls), 1)
            self.assertRegex(
                out.getvalue(),
                r"dfh planner: tick 3 done: 2 decision\(s\), 1 ok, "
                r"game tick 214190, \d+ms, rss \?MB")
            self._close(daemon)


class GameOverWiringTests(unittest.TestCase):
    """LP-16 wiring: a cleared export_region stops the loop cleanly.

    The dialogs-side flag is proven by test_dialogs.py; these
    tests prove the daemon side: on game_over the tick journals a
    game_over event, pauses the loop, and never reaches the
    planner — while an ordinary dismiss or a failed dismiss does
    none of that.
    """

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.client = object()
        daemon.poller = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _events(self, daemon):
        return [e["kind"] for e in daemon.journal.recent_events()]

    def _drive_dialog_tick(self, daemon, advance_result):
        """Run one _planner_tick with focus export_region and a
        canned dialogs.advance result. No game, no RPC."""
        daemon.planner = mock.Mock()
        daemon._at_depot_caravan = lambda: None
        daemon._trading_cache = {}
        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True, "focus": "export_region"}), \
                mock.patch("dfagent_harness.dialogs.advance",
                           return_value=advance_result):
            daemon._planner_tick()

    def test_game_over_journals_event_and_pauses_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._drive_dialog_tick(daemon, {
                "ok": True,
                "cleared": [{"focus": "export_region",
                             "focus_after": "title",
                             "dismissed": True, "removed": True}],
                "blocked_by": None,
                "reason": "clock advancing after dismiss rounds",
                "game_over": True})
            self.assertIn("game_over", self._events(daemon))
            # VG-43: the same fall is also the deduped fort_ended
            # event (the game_over row is kept: fort_reload /
            # fort_watch key the resurrection off it).
            self.assertIn("fort_ended", self._events(daemon))
            self.assertTrue(daemon._loop_paused)
            daemon.planner.tick.assert_not_called()
            self._close(daemon)

    def test_ordinary_dismiss_does_not_stop_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._drive_dialog_tick(daemon, {
                "ok": True,
                "cleared": [{"focus": "textviewer",
                             "focus_after": "dwarfmode/Default",
                             "dismissed": True, "removed": True}],
                "blocked_by": None,
                "reason": "clock advancing after dismiss rounds",
                "game_over": False})
            self.assertNotIn("game_over", self._events(daemon))
            self.assertFalse(daemon._loop_paused)
            self._close(daemon)

    def test_failed_export_region_dismiss_is_fort_ended_not_game_over(self):
        # VG-43 change to the LP-16 rule: a failed dismiss is still
        # not a game_over (that row means an export_region screen
        # was actually cleared, and the resurrection watcher keys
        # off it — a stuck screen needs a human, not a restart),
        # but the fort HAS fallen — the export_region modal only
        # appears after a fall — so the daemon journals fort_ended
        # and stops the loop instead of retrying the dismiss on a
        # dead fort forever.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._drive_dialog_tick(daemon, {
                "ok": False,
                "cleared": [],
                "blocked_by": "export_region",
                "reason": "dismiss of 'export_region' did not "
                          "remove the screen",
                "game_over": False})
            self.assertNotIn("game_over", self._events(daemon))
            self.assertIn("fort_ended", self._events(daemon))
            self.assertTrue(daemon._loop_paused)
            daemon.planner.tick.assert_not_called()
            self._close(daemon)


class _FastClock:
    """Fake ``time`` module for quicksave tests: sleep advances
    the clock, so the poll loop finishes in milliseconds
    offline. ``on_sleep`` runs on every sleep (used to fake a
    world.sav advance mid-poll)."""

    def __init__(self, on_sleep=None):
        self.now = 1_000_000.0
        self.on_sleep = on_sleep

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        if self.on_sleep:
            self.on_sleep()


class TestQuicksaveVerification(unittest.TestCase):
    """H8: _quicksave_if_due distinguishes the two success
    signals — no new dated backup AND no world.sav advance is
    a loud QUICKSAVE FAILED; world.sav advanced but no new
    backup is the softer dated-backups-off warning."""

    def _daemon(self, tmp):
        df_dir = tmp / "df"
        (df_dir / "data" / "save" / "region2").mkdir(parents=True)
        (df_dir / "data" / "save" / "region2" / "world.sav") \
            .write_bytes(b"x")
        # H9: /tmp is a 512M tmpfs, so the default 10 GiB
        # disk guard would trip these fixtures; the guard has
        # its own tests.
        daemon = Daemon(config=DaemonConfig(df_dir=str(df_dir), min_free_disk_bytes=0),
                        state_dir=tmp / "state")
        daemon.client = _SaveClient()
        return daemon, df_dir

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _events(self, daemon, kind):
        return [e["detail"] for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def _run_quicksave(self, daemon, clock):
        import dfagent_harness.daemon as daemon_mod
        with mock.patch.object(daemon_mod, "set_paused",
                               lambda client, paused: None), \
                mock.patch.object(daemon_mod, "time", clock):
            daemon._quicksave_if_due(force=True)

    def test_no_backup_no_sav_advance_is_loud_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _df_dir = self._daemon(Path(tmp))
            self._run_quicksave(daemon, _FastClock())
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("QUICKSAVE FAILED", errors[0])
            self.assertIn("world.sav did not advance", errors[0])
            self.assertIn("AUTOBACKUP", errors[0])
            self._close(daemon)

    def test_sav_advanced_without_backup_is_soft_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir = self._daemon(tmp)
            save_path = (df_dir / "data" / "save" / "region2"
                         / "world.sav")
            bumped = []

            def _bump_once():
                if not bumped:
                    bumped.append(True)
                    # Push the mtime past the pre-poll reading so
                    # the poll sees world.sav advance, with no new
                    # backup folder appearing.
                    future = time.time() + 3600
                    os.utime(save_path, (future, future))

            self._run_quicksave(daemon, _FastClock(_bump_once))
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertNotIn("QUICKSAVE FAILED", errors[0])
            self.assertIn("world.sav advanced", errors[0])
            self.assertIn("AUTOBACKUP", errors[0])
            self._close(daemon)

    def test_new_backup_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir = self._daemon(tmp)
            created = []

            def _drop_backup():
                if not created:
                    created.append(True)
                    (df_dir / "data" / "save"
                     / "region2-00125-04-13").mkdir()

            self._run_quicksave(daemon, _FastClock(_drop_backup))
            self.assertEqual(self._events(daemon, "daemon_error"),
                             [])
            self._close(daemon)


class TestDiskSpaceGuard(unittest.TestCase):
    """H9: _quicksave_if_due skips the save and journals a
    daemon_error when free disk is below
    config.min_free_disk_bytes — the game keeps playing, no
    backup is created, and the autosave flag is never set."""

    def _daemon(self, tmp, min_free_disk_bytes=None):
        df_dir = tmp / "df"
        (df_dir / "data" / "save" / "region2").mkdir(parents=True)
        (df_dir / "data" / "save" / "region2" / "world.sav") \
            .write_bytes(b"x")
        config = DaemonConfig(df_dir=str(df_dir))
        if min_free_disk_bytes is not None:
            config.min_free_disk_bytes = min_free_disk_bytes
        daemon = Daemon(config=config, state_dir=tmp / "state")
        daemon.client = _RecordingSaveClient()
        return daemon, df_dir

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _events(self, daemon, kind):
        return [e["detail"] for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def test_low_disk_skips_quicksave_and_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir = self._daemon(
                tmp, min_free_disk_bytes=10 ** 18)
            import dfagent_harness.daemon as daemon_mod
            with mock.patch.object(daemon_mod, "set_paused",
                                   lambda client, paused: None), \
                    mock.patch.object(daemon_mod, "time",
                                      _FastClock()):
                daemon._quicksave_if_due(force=True)
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("DISK SPACE LOW", errors[0])
            self.assertIn("quicksave skipped", errors[0])
            self.assertNotIn(
                "autosave_request",
                " ".join(daemon.client.calls))
            self.assertEqual(
                sorted(p.name for p in
                       (df_dir / "data" / "save").iterdir()),
                ["region2"])
            self._close(daemon)

    def test_default_threshold_is_10_gib(self):
        self.assertEqual(DaemonConfig().min_free_disk_bytes,
                         10 * 1024 ** 3)
        config = DaemonConfig.from_dict(
            {"min_free_disk_bytes": 5 * 1024 ** 3})
        self.assertEqual(config.min_free_disk_bytes,
                         5 * 1024 ** 3)

    def test_disk_space_ok_thresholds(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            ok, free = daemon_mod.disk_space_ok(tmp, 0)
            self.assertTrue(ok)
            self.assertGreater(free, 0)
            ok, _free = daemon_mod.disk_space_ok(tmp, 10 ** 18)
            self.assertFalse(ok)
            ok, free = daemon_mod.disk_space_ok(
                "/nonexistent-dir-urist-h9", 0)
            self.assertFalse(ok)
            self.assertEqual(free, -1)
        for bad in (-1, True, "10"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                daemon_mod.disk_space_ok("/tmp", bad)


class TestGhostSeedFreshDir(unittest.TestCase):
    """G2: the ghost seed must treat a missing events.jsonl as
    'no ghosts yet', not an error. A fresh state dir has no
    journal, and no ghosts exist on a fresh fort — the old code
    logged a daemon_error on every first start. Other failures
    (e.g. an unreadable journal) must still log."""

    def _daemon(self, tmp):
        df_dir = tmp / "df"
        df_dir.mkdir(parents=True)
        daemon = Daemon(config=DaemonConfig(df_dir=str(df_dir)),
                        state_dir=tmp / "state")
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _events(self, daemon, kind):
        return [e["detail"] for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def test_fresh_state_dir_seeds_no_ghosts_no_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(Path(tmp))
            # Fresh state dir: Daemon.__init__ created it, but no
            # events.jsonl exists yet (the bus only writes it
            # once start() runs).
            self.assertFalse(
                (Path(tmp) / "state" / "events.jsonl").exists())
            daemon._seed_ghost_names()
            self.assertEqual(daemon._ghost_names, set())
            self.assertEqual(self._events(daemon, "daemon_error"),
                             [])
            self.assertEqual(self._events(daemon, "ghosts_seeded"),
                             [])
            self._close(daemon)

    def test_existing_journal_with_ghost_report_seeds_name(self):
        # Report texts are live-grounded (test_lp13_slab.py):
        # Lòr Mebzuthkin's rise announcement and a follow
        # report from the 2026-11-29 journal.
        lines = [
            make_event("report", "notice", data={"text":
                "Lòr Mebzuthkin, Ghostly Carpenter has risen "
                "and is haunting the fortress!"}),
            make_event("report", "notice", data={"text":
                "Lòr Mebzuthkin, Ghostly Carpenter is following "
                "Litast Aknûnònul, Planter!"}),
            make_event("new_arrival", "notice",
                       data={"unit_id": 1234}),
            {"type": "report", "data": {"text": None}},
            "this line is not json",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp)
            (tmp / "state" / "events.jsonl").write_text(
                "\n".join(json.dumps(line) if not isinstance(
                    line, str) else line for line in lines) + "\n",
                encoding="utf-8")
            daemon._seed_ghost_names()
            self.assertEqual(daemon._ghost_names,
                             {"Lòr Mebzuthkin"})
            seeded = self._events(daemon, "ghosts_seeded")
            self.assertEqual(len(seeded), 1, seeded)
            self.assertIn("Lòr Mebzuthkin", seeded[0])
            self.assertEqual(self._events(daemon, "daemon_error"),
                             [])
            self._close(daemon)

    _GHOST_LINE = json.dumps({"type": "report", "data": {"text":
        "Lòr Mebzuthkin, Ghostly Carpenter has risen "
        "and is haunting the fortress!"}})

    def _seed_bytes(self, blob):
        """Seed from a journal holding exactly ``blob``; return
        (ghost_names, daemon_error details, ghosts_seeded
        details)."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp)
            (tmp / "state" / "events.jsonl").write_bytes(blob)
            daemon._seed_ghost_names()
            result = (set(daemon._ghost_names),
                      self._events(daemon, "daemon_error"),
                      self._events(daemon, "ghosts_seeded"))
            self._close(daemon)
            return result

    def test_empty_and_blank_journal_seed_nothing_no_error(self):
        # A journal the bus created but never wrote (or wrote
        # only blank lines to) is the same "no ghosts yet" as a
        # missing one: no names, no error, no seeded row.
        for blob in (b"", b"\n", b"\n\n   \n\t\n", b"   "):
            with self.subTest(blob=blob):
                self.assertEqual(self._seed_bytes(blob),
                                 (set(), [], []))

    def test_dangling_symlink_journal_is_no_ghosts_yet(self):
        # events.jsonl as a symlink to a missing target raises
        # FileNotFoundError on open — same fresh-dir shape, must
        # stay silent.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp)
            (tmp / "state" / "events.jsonl").symlink_to(
                tmp / "state" / "gone.jsonl")
            daemon._seed_ghost_names()
            self.assertEqual(daemon._ghost_names, set())
            self.assertEqual(self._events(daemon, "daemon_error"),
                             [])
            self.assertEqual(self._events(daemon, "ghosts_seeded"),
                             [])
            self._close(daemon)

    def test_malformed_lines_never_abort_the_seed(self):
        # Every corrupt shape is skipped per line: a valid ghost
        # report AFTER the bad line still seeds, with no
        # daemon_error. The non-dict ``data`` shapes are the
        # regression: ``(data or {}).get(...)`` raised
        # AttributeError, aborting the whole seed, logging
        # 'ghost seed failed', and losing every later ghost.
        ghost = (self._GHOST_LINE + "\n").encode("utf-8")
        bad_lines = [
            b"this line is not json\n",
            b'{"type": "report", "data": {"text": "trunc\n',
            b"[]\n", b'"a string"\n', b"123\n", b"null\n",
            b"true\n",
            b'{"type": "report", "data": "oops"}\n',
            b'{"type": "report", "data": [1, 2]}\n',
            b'{"type": "report", "data": 7}\n',
            b'{"type": "report", "data": true}\n',
            b'{"type": "report", "data": null}\n',
            b'{"type": "report"}\n',
            b'{"type": ["report"], "data": {"text": "x"}}\n',
            b'{"type": "report", "data": {"text": ["x"]}}\n',
            b'{"type": "report", "data": {"text": 42}}\n',
            b"\xff\xfe not utf-8 \x80\x81\n",
        ]
        for bad in bad_lines:
            with self.subTest(bad=bad):
                names, errors, seeded = self._seed_bytes(bad + ghost)
                self.assertEqual(names, {"Lòr Mebzuthkin"})
                self.assertEqual(errors, [])
                self.assertEqual(len(seeded), 1, seeded)

    def test_malformed_line_after_ghost_keeps_seeded_row(self):
        # The mirror ordering: the ghost seeds first, then the
        # corrupt line must not turn the run into a
        # daemon_error or suppress the ghosts_seeded row.
        blob = (self._GHOST_LINE + "\n").encode("utf-8") \
            + b'{"type": "report", "data": "oops"}\n' \
            + (self._GHOST_LINE + "\n").encode("utf-8")
        names, errors, seeded = self._seed_bytes(blob)
        self.assertEqual(names, {"Lòr Mebzuthkin"})
        self.assertEqual(errors, [])
        # Duplicate announcements seed the name once.
        self.assertEqual(len(seeded), 1, seeded)
        self.assertIn("1 ghost name(s)", seeded[0])

    def test_unreadable_journal_still_logs_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp)
            # A directory where the journal file should be:
            # open() raises IsADirectoryError, which is NOT a
            # FileNotFoundError — the seed must still log.
            (tmp / "state" / "events.jsonl").mkdir()
            daemon._seed_ghost_names()
            self.assertEqual(daemon._ghost_names, set())
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("ghost seed failed", errors[0])
            self._close(daemon)


class _CollisionClient(_SaveClient):
    """Fake DFHack client for VG-44 collision tests: answers the
    save-dir probe, the in-game date probe, and the focus probe;
    records whether the autosave flag was ever set."""

    def __init__(self, save_dir="region2-00125-04-12",
                 date="129 220636", focus="dwarfmode/Default",
                 fail_focus=False):
        self.save_dir = save_dir
        self.date = date
        self.focus = focus
        self.fail_focus = fail_focus
        self.flag_set = False

    def run_lua(self, code, timeout=None):
        if "cur_savegame" in code:
            return self.save_dir
        if "cur_year" in code:
            return self.date
        if "autosave_request = true" in code:
            self.flag_set = True
            return ""
        return ""

    def run_lua_json(self, code, timeout=None):
        if self.fail_focus:
            raise TransportError("DF dead")
        return {"ok": True, "focus": self.focus}

    def close(self):
        pass


class TestQuicksaveCollision(unittest.TestCase):
    """VG-44: a quicksave must never overwrite an existing dated
    backup. The pre-check skips the save (and journals the skip)
    when the autosave's target name already holds a complete
    backup, and the post-save tripwire names any backup rewritten
    in place."""

    def _daemon(self, tmp, date="129 220636",
                focus="dwarfmode/Default", fail_focus=False,
                backup_bytes=b"pinned-07-16"):
        # The live save is region2-00125-04-12; the 07-16 dated
        # backup is the restore point (date 129 220636 == 07-16).
        df_dir = tmp / "df"
        save_root = df_dir / "data" / "save"
        (save_root / "region2-00125-04-12").mkdir(parents=True)
        (save_root / "region2-00125-04-12" / "world.sav") \
            .write_bytes(b"live")
        backup = save_root / "region2-00125-04-12-00129-07-16"
        backup.mkdir(parents=True)
        if backup_bytes is not None:
            (backup / "world.sav").write_bytes(backup_bytes)
        # H9: /tmp is a 512M tmpfs, so the default 10 GiB
        # disk guard would trip these fixtures; the guard has
        # its own tests.
        daemon = Daemon(config=DaemonConfig(df_dir=str(df_dir), min_free_disk_bytes=0),
                        state_dir=tmp / "state")
        daemon.client = _CollisionClient(
            date=date, focus=focus, fail_focus=fail_focus)
        return daemon, df_dir, backup

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _events(self, daemon, kind):
        return [e["detail"] for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def _run_quicksave(self, daemon, clock, force=True):
        import dfagent_harness.daemon as daemon_mod
        with mock.patch.object(daemon_mod, "set_paused",
                               lambda client, paused: None), \
                mock.patch.object(daemon_mod, "time", clock):
            daemon._quicksave_if_due(force=force)

    def test_same_date_backup_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, _df_dir, backup = self._daemon(tmp)
            before = (backup / "world.sav").read_bytes()
            self._run_quicksave(daemon, _FastClock())
            # The flag was never set: no autosave was triggered.
            self.assertFalse(daemon.client.flag_set)
            # The pinned backup is byte-identical.
            self.assertEqual((backup / "world.sav").read_bytes(),
                             before)
            skipped = self._events(daemon, "quicksave_skipped")
            self.assertEqual(len(skipped), 1, skipped)
            self.assertIn("region2-00125-04-12-00129-07-16",
                          skipped[0])
            self.assertEqual(self._events(daemon, "daemon_error"),
                             [])
            self._close(daemon)

    def test_tick_path_skip_when_due(self):
        # The interval path (force=False), not just the forced
        # one: an aged _last_quicksave with a colliding date
        # skips instead of saving.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, _df_dir, backup = self._daemon(tmp)
            daemon._last_quicksave = 0
            self._run_quicksave(daemon, _FastClock(), force=False)
            self.assertFalse(daemon.client.flag_set)
            self.assertEqual((backup / "world.sav").read_bytes(),
                             b"pinned-07-16")
            self.assertEqual(
                len(self._events(daemon, "quicksave_skipped")), 1)
            self._close(daemon)

    def test_different_date_proceeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            # year_tick 221836 is one in-game day later: 07-17.
            daemon, df_dir, _backup = self._daemon(
                tmp, date="129 221836")
            created = []

            def _drop_backup():
                if not created:
                    created.append(True)
                    (df_dir / "data" / "save"
                     / "region2-00125-04-12-00129-07-17").mkdir()

            self._run_quicksave(daemon, _FastClock(_drop_backup))
            self.assertTrue(daemon.client.flag_set)
            self.assertEqual(
                self._events(daemon, "quicksave_skipped"), [])
            self.assertEqual(self._events(daemon, "daemon_error"),
                             [])
            self._close(daemon)

    def test_partial_backup_without_world_sav_does_not_block(self):
        # A dated dir with no world.sav is a partial backup, not
        # a restore point — the save proceeds and DF may overwrite
        # the partial dir.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir, _backup = self._daemon(
                tmp, backup_bytes=None)
            created = []

            def _drop_backup():
                if not created:
                    created.append(True)
                    (df_dir / "data" / "save"
                     / "region2-00125-04-12-00129-07-17").mkdir()

            self._run_quicksave(daemon, _FastClock(_drop_backup))
            self.assertTrue(daemon.client.flag_set)
            self.assertEqual(
                self._events(daemon, "quicksave_skipped"), [])
            self._close(daemon)

    def test_unreadable_date_proceeds(self):
        # Fail-open: a date the parser rejects must not block a
        # save (the tripwire below is the backstop).
        for date in ("", "garbage", "129", "129 403200",
                     "129 abc", "0 220636"):
            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                daemon, df_dir, _backup = self._daemon(
                    tmp, date=date)
                created = []

                def _drop_backup():
                    if not created:
                        created.append(True)
                        (df_dir / "data" / "save"
                         / "region2-00125-04-12-00129-07-17").mkdir()

                self._run_quicksave(daemon,
                                    _FastClock(_drop_backup))
                self.assertTrue(daemon.client.flag_set, date)
                self.assertEqual(
                    self._events(daemon, "quicksave_skipped"), [],
                    date)
                self._close(daemon)

    def test_no_fort_loaded_skips_in_quicksave_itself(self):
        # The endpoint path (m1 exit quicksave) reaches
        # _quicksave_if_due directly, bypassing stop()'s guard —
        # the choke point guards it too.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, _df_dir, backup = self._daemon(
                tmp, focus="title")
            self._run_quicksave(daemon, _FastClock())
            self.assertFalse(daemon.client.flag_set)
            self.assertEqual((backup / "world.sav").read_bytes(),
                             b"pinned-07-16")
            skipped = self._events(daemon, "quicksave_skipped")
            self.assertEqual(len(skipped), 1, skipped)
            self.assertIn("no fort loaded", skipped[0])
            self._close(daemon)

    def test_unknown_fort_proceeds(self):
        # A failed focus probe is unknown, not "no fort" — the
        # save is attempted, as in stop().
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir, _backup = self._daemon(
                tmp, date="129 221836", fail_focus=True)
            created = []

            def _drop_backup():
                if not created:
                    created.append(True)
                    (df_dir / "data" / "save"
                     / "region2-00125-04-12-00129-07-17").mkdir()

            self._run_quicksave(daemon, _FastClock(_drop_backup))
            self.assertTrue(daemon.client.flag_set)
            self.assertEqual(
                self._events(daemon, "quicksave_skipped"), [])
            self._close(daemon)

    def test_overwrite_tripwire_names_rewritten_backup(self):
        # The backstop: with a different date (no skip), a
        # pre-existing backup whose world.sav changes mid-poll is
        # named in a loud daemon_error, and the misleading
        # "dated backups are off" row does NOT fire alongside it.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir, backup = self._daemon(
                tmp, date="129 221836")
            save_path = (df_dir / "data" / "save"
                         / "region2-00125-04-12" / "world.sav")
            bumped = []

            def _bump_both():
                if not bumped:
                    bumped.append(True)
                    future = time.time() + 3600
                    os.utime(backup / "world.sav",
                             (future, future))
                    os.utime(save_path, (future, future))

            self._run_quicksave(daemon, _FastClock(_bump_both))
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("QUICKSAVE OVERWROTE", errors[0])
            self.assertIn("region2-00125-04-12-00129-07-16",
                          errors[0])
            self.assertNotIn("dated backups are off", errors[0])
            self._close(daemon)


class _Gen2Client(_SaveClient):
    """Fake DFHack client for gen2 quicksave tests: answers the
    save-dir probe with the S2 fort dir, the in-game date probe,
    and the focus probe; records whether the autosave flag was
    ever set."""

    SAVE_DIR = "gen2-region7-00332-01-15"
    # In-game date 333-07-16 (year_tick 220636): the next
    # autosave writes gen2-region7-00332-0-00333-07-16 under
    # the truncated 20-char stem, not the full dir name.
    DATE = "333 220636"
    EXPECTED_BACKUP = "gen2-region7-00332-0-00333-07-16"

    def __init__(self, date=DATE, focus="dwarfmode/Default",
                 fail_probe=False):
        self.date = date
        self.focus = focus
        self.fail_probe = fail_probe
        self.flag_set = False

    def run_lua(self, code, timeout=None):
        if "cur_savegame" in code:
            if self.fail_probe:
                raise RuntimeError("RPC down")
            return self.SAVE_DIR
        if "cur_year" in code:
            return self.date
        if "autosave_request = true" in code:
            self.flag_set = True
            return ""
        return ""

    def run_lua_json(self, code, timeout=None):
        return {"ok": True, "focus": self.focus}


class TestQuicksaveGen2SaveDir(unittest.TestCase):
    """Probe-guard fix (2026-12-03): the quicksave probe must
    resolve the S2 fort dir gen2-region7-00332-01-15 — which
    does not start with "region" — and the verification must
    see its dated backups, which DF writes under the truncated
    20-char stem gen2-region7-00332-0. The old code watched
    the stale bare region2 and failed every S2 attempt
    unverified (5 attempts, 0 verified, 2026-12-03)."""

    def _daemon(self, tmp, date=_Gen2Client.DATE,
                focus="dwarfmode/Default", fail_probe=False,
                backup_bytes=None):
        # The live save is gen2-region7-00332-01-15; the 07-16
        # dated backup is the restore point (date 333 220636
        # == 07-16), written under the truncated stem.
        df_dir = tmp / "df"
        save_root = df_dir / "data" / "save"
        (save_root / _Gen2Client.SAVE_DIR).mkdir(parents=True)
        (save_root / _Gen2Client.SAVE_DIR / "world.sav") \
            .write_bytes(b"live")
        backup = None
        if backup_bytes is not None:
            backup = save_root / _Gen2Client.EXPECTED_BACKUP
            backup.mkdir(parents=True)
            (backup / "world.sav").write_bytes(backup_bytes)
        # H9: /tmp is a 512M tmpfs, so the default 10 GiB
        # disk guard would trip these fixtures; the guard has
        # its own tests.
        daemon = Daemon(config=DaemonConfig(df_dir=str(df_dir), min_free_disk_bytes=0),
                        state_dir=tmp / "state")
        daemon.client = _Gen2Client(
            date=date, focus=focus, fail_probe=fail_probe)
        return daemon, df_dir, backup

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _events(self, daemon, kind):
        return [e["detail"] for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def _run_quicksave(self, daemon, clock, force=True):
        import dfagent_harness.daemon as daemon_mod
        with mock.patch.object(daemon_mod, "set_paused",
                               lambda client, paused: None), \
                mock.patch.object(daemon_mod, "time", clock):
            daemon._quicksave_if_due(force=force)

    def test_backup_stems(self):
        # The stem rule, mirrored from reload_fort/fort_watch:
        # a short name has one stem; a long name backs up under
        # its first 20 chars too.
        import dfagent_harness.daemon as daemon_mod
        self.assertEqual(daemon_mod._backup_stems("region2"),
                         ("region2",))
        self.assertEqual(
            daemon_mod._backup_stems("region2-00125-04-12"),
            ("region2-00125-04-12",))
        self.assertEqual(
            daemon_mod._backup_stems("gen2-region7-00332-01-15"),
            ("gen2-region7-00332-01-15", "gen2-region7-00332-0"))

    def test_expected_backup_name_uses_truncated_stem(self):
        # The VG-44 collision pre-check must name the dir DF
        # actually writes, or it is blind for long-named saves.
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _df_dir, _backup = self._daemon(Path(tmp))
            self.assertEqual(
                daemon._expected_backup_name(
                    "gen2-region7-00332-01-15"),
                "gen2-region7-00332-0-00333-07-16")
            self.assertEqual(
                daemon._expected_backup_name("region2-00125-04-12"),
                "region2-00125-04-12-00333-07-16")
            self._close(daemon)

    def test_snapshot_lists_truncated_backups(self):
        # The save-dir snapshot sees the truncated-stem backup
        # set, so the baseline names the gen2 dir and its
        # backups instead of "mtime absent; backups: none".
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir, _backup = self._daemon(
                tmp, backup_bytes=b"pinned-07-16")
            mtime, backups = daemon._vg36c_snapshot_save_dir()
            save_path = (df_dir / "data" / "save"
                         / _Gen2Client.SAVE_DIR / "world.sav")
            self.assertEqual(mtime, save_path.stat().st_mtime)
            self.assertIn(_Gen2Client.SAVE_DIR, backups)
            self.assertIn(_Gen2Client.EXPECTED_BACKUP, backups)
            self.assertEqual(daemon._vg36c_save_dir,
                             _Gen2Client.SAVE_DIR)
            self._close(daemon)

    def test_new_truncated_backup_is_silent(self):
        # A new dated backup under the truncated stem verifies
        # the save: no loud failure, no soft warning.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir, _backup = self._daemon(tmp)
            created = []

            def _drop_backup():
                if not created:
                    created.append(True)
                    (df_dir / "data" / "save"
                     / _Gen2Client.EXPECTED_BACKUP).mkdir()

            self._run_quicksave(daemon, _FastClock(_drop_backup))
            self.assertTrue(daemon.client.flag_set)
            self.assertEqual(self._events(daemon, "daemon_error"),
                             [])
            self._close(daemon)

    def test_sav_advanced_without_backup_is_soft_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir, _backup = self._daemon(tmp)
            save_path = (df_dir / "data" / "save"
                         / _Gen2Client.SAVE_DIR / "world.sav")
            bumped = []

            def _bump_once():
                if not bumped:
                    bumped.append(True)
                    future = time.time() + 3600
                    os.utime(save_path, (future, future))

            clock = _FastClock(_bump_once)
            self._run_quicksave(daemon, clock)
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertNotIn("QUICKSAVE FAILED", errors[0])
            self.assertIn("world.sav advanced", errors[0])
            self.assertIn(_Gen2Client.SAVE_DIR, errors[0])
            # The failure still fires, but only after the
            # grace: one 5 s poll iteration (the bump breaks
            # it out at once) + the 2 s grace re-list, which
            # finds nothing new.
            self.assertAlmostEqual(clock.now - 1_000_000.0, 7.0)
            self._close(daemon)

    def test_no_backup_no_sav_advance_is_loud_failure(self):
        # The S2 shape, fixed: the failure names the gen2 dir,
        # not the stale bare region2.
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _df_dir, _backup = self._daemon(Path(tmp))
            self._run_quicksave(daemon, _FastClock())
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("QUICKSAVE FAILED", errors[0])
            self.assertIn(_Gen2Client.SAVE_DIR, errors[0])
            self.assertNotIn("no new region2 backup", errors[0])
            self._close(daemon)

    def test_same_date_truncated_backup_is_not_overwritten(self):
        # The VG-44 pre-check works for long names too: the
        # same-date backup under the truncated stem blocks the
        # save and is left byte-identical.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, _df_dir, backup = self._daemon(
                tmp, backup_bytes=b"pinned-07-16")
            before = (backup / "world.sav").read_bytes()
            self._run_quicksave(daemon, _FastClock())
            self.assertFalse(daemon.client.flag_set)
            self.assertEqual((backup / "world.sav").read_bytes(),
                             before)
            skipped = self._events(daemon, "quicksave_skipped")
            self.assertEqual(len(skipped), 1, skipped)
            self.assertIn(_Gen2Client.EXPECTED_BACKUP, skipped[0])
            self.assertEqual(self._events(daemon, "daemon_error"),
                             [])
            self._close(daemon)

    def test_overwrite_tripwire_names_truncated_backup(self):
        # The tripwire snapshot covers truncated-stem backups:
        # with a different date (no skip), a pre-existing
        # backup whose world.sav changes mid-poll is named.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            # year_tick 221836 is one in-game day later: 07-17.
            daemon, df_dir, backup = self._daemon(
                tmp, date="333 221836", backup_bytes=b"pinned-07-16")
            save_path = (df_dir / "data" / "save"
                         / _Gen2Client.SAVE_DIR / "world.sav")
            bumped = []

            def _bump_both():
                if not bumped:
                    bumped.append(True)
                    future = time.time() + 3600
                    os.utime(backup / "world.sav",
                             (future, future))
                    os.utime(save_path, (future, future))

            self._run_quicksave(daemon, _FastClock(_bump_both))
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("QUICKSAVE OVERWROTE", errors[0])
            self.assertIn(_Gen2Client.EXPECTED_BACKUP, errors[0])
            self.assertNotIn("dated backups are off", errors[0])
            self._close(daemon)

    def test_unknown_save_dir_fails_loud_without_attempt(self):
        # No live read and no dir ever read: the save is not
        # attempted against a guessed dir — the failure names
        # the reason instead of burning the 90 s poll on a
        # stale dir.
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _df_dir, _backup = self._daemon(
                Path(tmp), fail_probe=True)
            self._run_quicksave(daemon, _FastClock())
            self.assertFalse(daemon.client.flag_set)
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("QUICKSAVE FAILED", errors[0])
            self.assertIn("save dir unknown", errors[0])
            self.assertEqual(
                self._events(daemon, "quicksave_skipped"), [])
            self._close(daemon)


class _DialogQuicksaveClient(_Gen2Client):
    """_Gen2Client with a stateful focus, a dismissable dialog,
    and a readable autosave flag — the shutdown-quicksave-flake
    fixture."""

    def __init__(self, focus="dwarfmode/Default", dismiss=True):
        super().__init__(focus=focus)
        self.dismiss_ok = dismiss
        self.dismiss_calls = 0

    def run_lua(self, code, timeout=None):
        if "autosave_request = true" in code:
            self.flag_set = True
            return ""
        if "autosave_request" in code:
            return "true" if self.flag_set else "false"
        return super().run_lua(code, timeout)

    def run_lua_json(self, code, timeout=None):
        if "screen.dismiss" in code:
            self.dismiss_calls += 1
            if not self.dismiss_ok:
                return {"is_dismissed": False, "vs": "viewscreen"}
            self.focus = "dwarfmode/Default"
            return {"is_dismissed": True, "vs": "viewscreen_noblest"}
        return {"ok": True, "focus": self.focus}


class TestQuicksaveShutdownFlake(unittest.TestCase):
    """Shutdown-quicksave flake (2026-12-04): four consecutive
    stop-time failures were three different faults — a slow save
    past the 90 s poll, a blocking dialog the flag never got past,
    and RPC timeouts while DF serializes. The fix: dismiss a
    blocking dialog first, poll 150 s with a staging-progress
    extension, tolerate the unpause RPC timing out, and tell a
    still-writing save (INCOMPLETE) from one that never started
    (FAILED, with the cause named)."""

    def _daemon(self, tmp, focus="dwarfmode/Default", dismiss=True,
                staging=False):
        df_dir = tmp / "df"
        save_root = df_dir / "data" / "save"
        (save_root / _Gen2Client.SAVE_DIR).mkdir(parents=True)
        (save_root / _Gen2Client.SAVE_DIR / "world.sav") \
            .write_bytes(b"live")
        staging_path = save_root / "current" / "world.sav"
        if staging:
            staging_path.parent.mkdir(parents=True, exist_ok=True)
            staging_path.write_bytes(b"seed")
        daemon = Daemon(config=DaemonConfig(df_dir=str(df_dir), min_free_disk_bytes=0),
                        state_dir=tmp / "state")
        daemon.client = _DialogQuicksaveClient(focus=focus,
                                               dismiss=dismiss)
        return daemon, df_dir

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _events(self, daemon, kind):
        return [e["detail"] for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def _run_quicksave(self, daemon, clock, set_paused_impl=None,
                       get_paused_impl=None):
        import dfagent_harness.daemon as daemon_mod
        patches = [
            mock.patch.object(
                daemon_mod, "set_paused",
                set_paused_impl or (lambda client, paused: None)),
            mock.patch.object(daemon_mod, "time", clock)]
        if get_paused_impl is not None:
            patches.append(mock.patch.object(
                daemon_mod, "get_paused", get_paused_impl))
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            daemon._quicksave_if_due(force=True)

    def test_dialog_dismissed_then_save_succeeds(self):
        # The live 2261 shape: the noble-list dialog is open,
        # the runway dismiss clears it, and the save lands.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir = self._daemon(
                tmp, focus="layer_noblelist/List")
            created = []

            def _drop_backup():
                if not created:
                    created.append(True)
                    (df_dir / "data" / "save"
                     / "gen2-region7-00332-0-00333-07-17").mkdir()

            self._run_quicksave(daemon, _FastClock(_drop_backup))
            self.assertEqual(daemon.client.dismiss_calls, 1)
            self.assertTrue(daemon.client.flag_set)
            self.assertEqual(self._events(daemon, "daemon_error"), [])
            dismissed = self._events(daemon, "dialog_dismissed")
            self.assertEqual(len(dismissed), 1, dismissed)
            self.assertIn("pre-quicksave runway", dismissed[0])
            self._close(daemon)

    def test_undismissable_dialog_blocks_without_burning_poll(self):
        # A liaison meeting cannot be dismissed (dismiss
        # re-creates it): the save is refused at once, the flag
        # is never set, and no poll time is burned.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, _df_dir = self._daemon(tmp, focus="topicmeeting")
            clock = _FastClock()
            self._run_quicksave(daemon, clock)
            self.assertFalse(daemon.client.flag_set)
            self.assertEqual(clock.now, 1_000_000.0)
            blocked = self._events(daemon, "quicksave_blocked")
            self.assertEqual(len(blocked), 1, blocked)
            self.assertIn("topicmeeting", blocked[0])
            self.assertEqual(self._events(daemon, "daemon_error"), [])
            self._close(daemon)

    def test_slow_save_gets_extension_and_succeeds(self):
        # The save takes 160 s — past the 150 s poll but inside
        # the progress extension, while the staging file keeps
        # growing. The old 90 s poll would have failed this at
        # 90 s with a false QUICKSAVE FAILED.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir = self._daemon(tmp, staging=True)
            save_root = df_dir / "data" / "save"
            staging_path = save_root / "current" / "world.sav"
            calls = []

            def _grow_and_save():
                calls.append(True)
                with open(staging_path, "ab") as handle:
                    handle.write(b"x")
                if len(calls) == 32:  # 160 s of fake poll time
                    (save_root / "gen2-region7-00332-0-00333-07-17") \
                        .mkdir()

            clock = _FastClock(_grow_and_save)
            self._run_quicksave(daemon, clock)
            self.assertEqual(self._events(daemon, "daemon_error"), [])
            self.assertGreater(clock.now - 1_000_000.0, 150.0)
            self._close(daemon)

    def test_still_writing_at_deadline_is_incomplete_not_failed(self):
        # The staging file grows forever and no backup ever
        # lands: the poll expires (150 s + 30 s extension) and
        # the row says INCOMPLETE — the backup may still land
        # after shutdown — never the false FAILED.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir = self._daemon(tmp, staging=True)
            staging_path = (df_dir / "data" / "save" / "current"
                            / "world.sav")

            def _grow():
                with open(staging_path, "ab") as handle:
                    handle.write(b"x")

            clock = _FastClock(_grow)
            self._run_quicksave(daemon, clock)
            # 150 s poll + 30 s extension + the 2 s grace
            # re-list, which the failure verdict pays before
            # declaring INCOMPLETE.
            self.assertAlmostEqual(clock.now - 1_000_000.0, 182.0)
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("QUICKSAVE INCOMPLETE", errors[0])
            self.assertNotIn("QUICKSAVE FAILED", errors[0])
            self._close(daemon)

    def test_never_started_names_flag_still_set(self):
        # No dialog, no staging, no backup, game running, flag
        # still set: the failure names the cause instead of
        # the generic "did not process".
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, _df_dir = self._daemon(tmp)
            self._run_quicksave(daemon, _FastClock(),
                                get_paused_impl=lambda client: False)
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("QUICKSAVE FAILED", errors[0])
            self.assertIn("never started", errors[0])
            self.assertIn("flag is still set", errors[0])
            self._close(daemon)

    def test_never_started_names_dialog_opened_mid_window(self):
        # The runway was clear, but a dialog opened while the
        # game ran: the post-poll probe names it.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, _df_dir = self._daemon(tmp)
            opened = []

            def _open_dialog():
                if not opened:
                    opened.append(True)
                    daemon.client.focus = "layer_noblelist/List"

            self._run_quicksave(daemon, _FastClock(_open_dialog),
                                get_paused_impl=lambda client: False)
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("QUICKSAVE FAILED", errors[0])
            self.assertIn("blocking dialog 'layer_noblelist/List'",
                          errors[0])
            self._close(daemon)

    def test_unpause_timeout_does_not_abort_save(self):
        # The unpause verification read times out once the save
        # it triggered starts serializing (live event 2292):
        # the file poll still runs and the save still counts.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir = self._daemon(tmp)
            created = []

            def _drop_backup():
                if not created:
                    created.append(True)
                    (df_dir / "data" / "save"
                     / "gen2-region7-00332-0-00333-07-17").mkdir()

            def _set_paused(client, paused):
                if paused is False:
                    raise TransportError("timed out after 30.0s")

            self._run_quicksave(daemon, _FastClock(_drop_backup),
                                set_paused_impl=_set_paused)
            self.assertTrue(daemon.client.flag_set)
            self.assertEqual(self._events(daemon, "daemon_error"), [])
            self._close(daemon)

    def test_late_backup_in_grace_is_not_a_false_alarm(self):
        # Live 2026-12-04, daemon_error 2772: world.sav had
        # advanced, the poll broke out, and the dated backup
        # landed ~0.6 s after the poll's final listing (dir
        # mtime 06:25:34.7, error 06:25:35.3) — the check
        # declared "no new backup appeared" for a save that
        # was never lost. The grace re-list must see the
        # late backup and stay silent.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon, df_dir = self._daemon(tmp)
            save_root = df_dir / "data" / "save"
            save_path = (save_root / _Gen2Client.SAVE_DIR
                         / "world.sav")
            state = {"bumped": False, "dropped": False}
            clock = _FastClock()

            def _race():
                if not state["bumped"]:
                    state["bumped"] = True
                    future = time.time() + 3600
                    os.utime(save_path, (future, future))
                elif not state["dropped"]:
                    # The first sleep after the bump is the
                    # grace sleep: the poll already broke out
                    # in the iteration that saw world.sav
                    # advance, so no poll listing can see
                    # this dir — only the grace re-list can.
                    state["dropped"] = True
                    (save_root
                     / "gen2-region7-00332-0-00333-07-17").mkdir()

            clock.on_sleep = _race
            self._run_quicksave(daemon, clock)
            self.assertTrue(state["dropped"])
            self.assertTrue(
                (save_root / "gen2-region7-00332-0-00333-07-17")
                .is_dir())
            self.assertEqual(self._events(daemon, "daemon_error"),
                             [])
            # One 5 s poll iteration (the bump breaks it out
            # at once) + the 2 s grace: the silence above is
            # the grace re-list's doing, not a poll sighting.
            self.assertAlmostEqual(clock.now - 1_000_000.0, 7.0)
            self._close(daemon)


class TestParseGameDate(unittest.TestCase):
    """VG-44: _parse_game_date / _dated_backup_name — the
    malformed-input table (AGENTS.md rule)."""

    def test_parse_game_date_table(self):
        import dfagent_harness.daemon as daemon_mod
        cases = [
            (None, None),
            (123, None),
            ("", None),
            ("129", None),
            ("129 220636 extra", None),
            ("abc 220636", None),
            ("129 abc", None),
            ("129.0 220636", None),
            ("0 220636", None),
            ("-1 220636", None),
            ("129 -1", None),
            ("129 403200", None),
            ("true false", None),
            ("129 403199", (129, 403199)),
            ("129\t220636", (129, 220636)),
            ("  129  220636  ", (129, 220636)),
            ("129 220636\n", (129, 220636)),
            ("129 0", (129, 0)),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(
                    daemon_mod._parse_game_date(text), expected)

    def test_dated_backup_name_table(self):
        import dfagent_harness.daemon as daemon_mod
        name = daemon_mod._dated_backup_name
        self.assertEqual(name("region2-00125-04-12", 129, 220636),
                         "region2-00125-04-12-00129-07-16")
        self.assertEqual(name("region2-00125-04-12", 125, 100800),
                         "region2-00125-04-12-00125-04-01")
        self.assertEqual(name("region2-00125-04-12", 129, 0),
                         "region2-00125-04-12-00129-01-01")
        self.assertEqual(name("region2-00125-04-12", 129, 403199),
                         "region2-00125-04-12-00129-12-28")
        for bad in [(("region2", 0, 0), ValueError),
                    (("region2", True, 0), ValueError),
                    (("region2", 129, True), ValueError),
                    (("region2", 129, 403200), ValueError),
                    (("region2", 129, -1), ValueError),
                    (("region2", "129", 0), ValueError),
                    (("", 129, 0), ValueError),
                    ((None, 129, 0), ValueError)]:
            with self.subTest(bad=bad):
                self.assertRaises(bad[1], name, *bad[0])

    def test_dated_backup_name_matches_reload_parser(self):
        # The produced name parses back under reload_fort's
        # _DATE_RE (copied here; scripts/ is not importable from
        # tests): the date suffix is the in-game date.
        import dfagent_harness.daemon as daemon_mod
        date_re = re.compile(r"^(.+)-(\d{5})-(\d{2})-(\d{2})$")
        produced = daemon_mod._dated_backup_name(
            "region2-00125-04-12", 129, 220636)
        m = date_re.match(produced)
        self.assertIsNotNone(m, produced)
        self.assertEqual(m.group(1), "region2-00125-04-12")
        self.assertEqual(
            (int(m.group(2)), int(m.group(3)), int(m.group(4))),
            (129, 7, 16))


class TestDInitSettingsLogging(unittest.TestCase):
    """H8: _log_d_init_settings reads data/init/d_init.txt once
    and journals AUTOSAVE/AUTOBACKUP; a missing file or one
    with neither setting logs nothing. The hook lives in start();
    these tests call the method directly after construction."""

    def _daemon(self, tmp, d_init_text=None):
        df_dir = Path(tmp) / "df"
        if d_init_text is not None:
            init_dir = df_dir / "data" / "init"
            init_dir.mkdir(parents=True)
            (init_dir / "d_init.txt").write_text(d_init_text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            daemon = Daemon(
                config=DaemonConfig(df_dir=str(df_dir)),
                state_dir=Path(tmp) / "state")
            daemon._log_d_init_settings()
        return daemon, out.getvalue()

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _settings_events(self, daemon):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == "d_init_settings"]

    def test_autobackup_no_logs_warning_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon, printed = self._daemon(
                tmp, "[AUTOSAVE:SEASONAL]\n[AUTOBACKUP:NO]\n")
            events = self._settings_events(daemon)
            self.assertEqual(len(events), 1, events)
            self.assertIn("AUTOSAVE=SEASONAL", events[0]["detail"])
            self.assertIn("AUTOBACKUP=NO", events[0]["detail"])
            self.assertIn("WARNING", events[0]["detail"])
            self.assertIn("d_init", printed)
            self.assertIn("AUTOBACKUP=NO", printed)
            self._close(daemon)

    def test_autobackup_yes_logs_without_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _printed = self._daemon(
                tmp, "[AUTOSAVE:NONE]\n[AUTOBACKUP:YES]\n")
            events = self._settings_events(daemon)
            self.assertEqual(len(events), 1, events)
            self.assertIn("AUTOSAVE=NONE", events[0]["detail"])
            self.assertIn("AUTOBACKUP=YES", events[0]["detail"])
            self.assertNotIn("WARNING", events[0]["detail"])
            self._close(daemon)

    def test_missing_d_init_logs_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _printed = self._daemon(tmp)
            self.assertEqual(self._settings_events(daemon), [])
            self._close(daemon)

    def test_d_init_without_either_setting_logs_nothing(self):
        # Malformed-input rule: comment-only / garbage content
        # degrades to silence, never a crash or a bogus event.
        with tempfile.TemporaryDirectory() as tmp:
            daemon, _printed = self._daemon(
                tmp, "Use these to control saving.\n"
                     "[AUTOSAVE_PAUSE:NO]\n[NOT_A_SETTING]\n")
            self.assertEqual(self._settings_events(daemon), [])
            self._close(daemon)


class TestDialogAdvanceFailureLogging(unittest.TestCase):
    """VG-36b: a dialog-advance exception must name the probed
    focus in the print line AND journal a dialog_advance_failed
    event carrying it — the tick is still skipped and retried
    next tick."""

    def _daemon(self, tmp):
        # VG-36d gate fix (coordinator): pin df_dir to a temp dir
        # with no save, so the failure-path save-dir sample is
        # deterministically "absent". DaemonConfig() defaults df_dir
        # to <repo>/third_party/df_47_05, which HAS a world.sav in
        # the main repo (but not in a worktree) — the test passed
        # in the worktree and failed on the merged tree.
        daemon = Daemon(config=DaemonConfig(df_dir=str(Path(tmp) / "df")),
                        state_dir=Path(tmp))
        daemon.client = object()
        daemon.poller = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _drive_failing_dialog_tick(self, daemon, focus):
        """Run one _planner_tick with a non-Default focus and a
        dialogs.advance that raises like the 2026-11-30 crash
        (connection closed mid-read). No game, no RPC."""
        daemon.planner = mock.Mock()
        daemon._at_depot_caravan = lambda: None
        daemon._trading_cache = {}
        out = io.StringIO()
        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True, "focus": focus}), \
                mock.patch(
                    "dfagent_harness.dialogs.advance",
                    side_effect=ConnectionError(
                        "connection closed by server while reading "
                        "8 bytes (0 received)")), \
                contextlib.redirect_stdout(out):
            daemon._planner_tick()
        return out.getvalue()

    def test_advance_failure_names_focus_in_print_and_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            printed = self._drive_failing_dialog_tick(
                daemon, "dwarfmode/Trade")
            # VG-36d: the print line carries the full failure
            # detail (step + flag/mtime sample at the failure
            # point); the client here is a bare object(), so the
            # flag sample reads unknown and the save dir is absent.
            self.assertIn(
                "dialog advance failed: focus 'dwarfmode/Trade': "
                "connection closed by server",
                printed)
            self.assertIn("flag=unknown", printed)
            self.assertIn("world.sav mtime=absent", printed)
            events = [e for e in daemon.journal.recent_events()
                      if e["kind"] == "dialog_advance_failed"]
            self.assertEqual(len(events), 1, events)
            self.assertIn("dwarfmode/Trade", events[0]["detail"])
            self.assertIn("connection closed by server",
                          events[0]["detail"])
            self.assertIn("flag=unknown", events[0]["detail"])
            self.assertIn("world.sav mtime=absent",
                          events[0]["detail"])
            # Control flow unchanged: the tick is skipped, the
            # planner never runs, the loop is not stopped.
            daemon.planner.tick.assert_not_called()
            self.assertFalse(daemon._loop_paused)
            self._close(daemon)

    def test_no_event_when_tick_skips_before_advance(self):
        # A failed focus probe yields focus None, fort_loaded is
        # False, and the tick skips before dialogs.advance is
        # even reached: no dialog_advance_failed event. (This
        # pins the reachability: the event only fires when
        # advance itself was attempted.)
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.planner = mock.Mock()
            daemon._at_depot_caravan = lambda: None
            daemon._trading_cache = {}
            out = io.StringIO()
            with mock.patch(
                    "dfagent_harness.ui.get_focus",
                    return_value={"ok": False, "focus": None}), \
                    mock.patch(
                        "dfagent_harness.dialogs.advance",
                        side_effect=RuntimeError("boom")), \
                    contextlib.redirect_stdout(out):
                daemon._planner_tick()
            # get_focus ok=False -> focus None -> fort_loaded(None)
            # is False, so the tick skips before dialogs.advance
            # is even reached: no dialog_advance_failed event.
            events = [e for e in daemon.journal.recent_events()
                      if e["kind"] == "dialog_advance_failed"]
            self.assertEqual(events, [])
            daemon.planner.tick.assert_not_called()
            self._close(daemon)


class _FlagClient:
    """Fake DFHack client for VG-36c trace tests: run_lua answers
    the flag probe from ``flag`` and the save-dir probe with
    ``save_dir`` (a raw Lua-print string; None answers None).
    ``fail_flag`` / ``fail_all`` make the matching reads raise,
    as a dead RPC would."""

    def __init__(self, flag=False, fail_flag=False, fail_all=False,
                 save_dir="region2"):
        self.flag = flag
        self.fail_flag = fail_flag
        self.fail_all = fail_all
        self.save_dir = save_dir

    def run_lua(self, code, timeout=None):
        if self.fail_all:
            raise RuntimeError("RPC down")
        if "autosave_request" in code:
            if self.fail_flag:
                raise RuntimeError("RPC down")
            return "true" if self.flag else "false"
        if "cur_savegame" in code:
            return self.save_dir
        return ""

    def close(self):
        pass


class TestVG36cFlagTrace(unittest.TestCase):
    """VG-36c flag-per-tick instrumentation: the autosave_request
    flag is read once per planner tick and journaled only when it
    changes (plus once at start), and the save dir is watched the
    same way. Logging-only: an RPC failure in either read must
    never fail the tick. No live game needed."""

    def _daemon(self, tmp, client):
        df_dir = Path(tmp) / "df"
        save = df_dir / "data" / "save" / "region2"
        save.mkdir(parents=True)
        (save / "world.sav").write_bytes(b"x")
        daemon = Daemon(config=DaemonConfig(df_dir=str(df_dir)),
                        state_dir=Path(tmp) / "state")
        daemon.client = client
        daemon.planner = mock.Mock()
        daemon.planner.ticks = 3
        return daemon, df_dir

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _events(self, daemon, kind=None):
        # recent_events is newest-first; reverse to chronological.
        events = list(reversed(daemon.journal.recent_events()))
        if kind is not None:
            return [e for e in events if e["kind"] == kind]
        return events

    def test_parse_autosave_request_malformed_table(self):
        # Malformed-input rule: the flag parser takes untrusted
        # Lua output, so every malformed shape degrades to None
        # (unknown) instead of a guessed value.
        cases = [
            ("true", True), ("false", False),
            (" true\n", True), ("false\r\n", False),
            ("", None), ("   ", None), ("true false", None),
            ("True", None), ("TRUE", None), ("1", None),
            ("0", None), ("nil", None), ("yes", None),
            ("region2", None), (None, None), (123, None),
            (["true"], None),
        ]
        for text, expected in cases:
            with self.subTest(text=repr(text)):
                self.assertIs(
                    _parse_autosave_request(text), expected, text)

    def test_flag_journals_once_at_start_then_only_on_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(flag=False)
            daemon, _ = self._daemon(tmp, client)
            daemon._vg36c_baseline_at_start()
            initial = self._events(daemon, "autosave_request_initial")
            self.assertEqual(len(initial), 1)
            self.assertIn("initial value: false", initial[0]["detail"])
            self.assertIn("save_dir_baseline",
                          [e["kind"] for e in self._events(daemon)])
            # Same value, three ticks: silence.
            for _ in range(3):
                daemon._vg36c_trace_tick(214190)
            self.assertEqual(
                len(self._events(daemon, "autosave_request_initial")),
                1)
            self.assertEqual(
                self._events(daemon, "autosave_request_flipped"), [])
            # Flip to true: exactly one flipped event, unmissable.
            client.flag = True
            daemon._vg36c_trace_tick(214191)
            flipped = self._events(daemon, "autosave_request_flipped")
            self.assertEqual(len(flipped), 1)
            self.assertIn("false -> true", flipped[0]["detail"])
            self.assertIn("planner tick 3", flipped[0]["detail"])
            self.assertEqual(flipped[0]["tick"], 214191)
            # Still true: silence again.
            daemon._vg36c_trace_tick(214192)
            self.assertEqual(
                len(self._events(daemon, "autosave_request_flipped")),
                1)
            # Flip back: a second flipped event, the other way.
            client.flag = False
            daemon._vg36c_trace_tick(214193)
            flipped = self._events(daemon, "autosave_request_flipped")
            self.assertEqual(len(flipped), 2)
            self.assertIn("true -> false", flipped[1]["detail"])
            self._close(daemon)

    def test_flag_read_failure_leaves_unknown_then_initial_on_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(flag=True, fail_flag=True)
            daemon, _ = self._daemon(tmp, client)
            # A failed start-time read journals no flag event, and
            # the save-dir baseline still lands.
            daemon._vg36c_baseline_at_start()
            self.assertEqual(
                self._events(daemon, "autosave_request_initial"), [])
            self.assertEqual(len(self._events(daemon,
                                              "save_dir_baseline")),
                             1)
            # A failed tick read is silent, not a flip.
            daemon._vg36c_trace_tick(214190)
            self.assertEqual(
                self._events(daemon, "autosave_request_initial"), [])
            self.assertEqual(
                self._events(daemon, "autosave_request_flipped"), [])
            # RPC recovers: the first successful read journals as
            # the initial value, not a flip (there was no 'from').
            client.fail_flag = False
            daemon._vg36c_trace_tick(214191)
            initial = self._events(daemon, "autosave_request_initial")
            self.assertEqual(len(initial), 1)
            self.assertIn("initial value: true", initial[0]["detail"])
            self.assertEqual(
                self._events(daemon, "autosave_request_flipped"), [])
            self._close(daemon)

    def test_save_dir_journals_only_on_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(flag=False)
            daemon, df_dir = self._daemon(tmp, client)
            daemon._vg36c_baseline_at_start()
            save_path = (df_dir / "data" / "save" / "region2"
                         / "world.sav")
            # Unchanged: silence.
            daemon._vg36c_trace_tick(214190)
            self.assertEqual(
                self._events(daemon, "save_dir_changed"), [])
            # world.sav mtime moves: one event, before -> after.
            before = save_path.stat().st_mtime
            new_ns = int((before + 60.0) * 1e9)
            os.utime(save_path, ns=(new_ns, new_ns))
            daemon._vg36c_trace_tick(214191)
            changed = self._events(daemon, "save_dir_changed")
            self.assertEqual(len(changed), 1)
            self.assertIn("world.sav mtime", changed[0]["detail"])
            self.assertIn(str(before), changed[0]["detail"])
            self.assertIn("backups added: none", changed[0]["detail"])
            self.assertEqual(changed[0]["tick"], 214191)
            # No further move: silence.
            daemon._vg36c_trace_tick(214192)
            self.assertEqual(
                len(self._events(daemon, "save_dir_changed")), 1)
            # A new dated backup appears: one event naming it.
            backup = df_dir / "data" / "save" / "region2-00125-04-12"
            backup.mkdir()
            daemon._vg36c_trace_tick(214193)
            changed = self._events(daemon, "save_dir_changed")
            self.assertEqual(len(changed), 2)
            self.assertIn("region2-00125-04-12", changed[1]["detail"])
            self.assertIn("backups added: region2-00125-04-12",
                          changed[1]["detail"])
            # It disappears again: one event naming the removal.
            backup.rmdir()
            daemon._vg36c_trace_tick(214194)
            changed = self._events(daemon, "save_dir_changed")
            self.assertEqual(len(changed), 3)
            self.assertIn("backups removed: region2-00125-04-12",
                          changed[2]["detail"])
            self._close(daemon)

    def test_rpc_failure_in_either_read_does_not_fail_tick(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(flag=False, fail_all=True)
            daemon, _ = self._daemon(tmp, client)
            # Baseline and trace both survive a dead RPC: no raise,
            # no flag event (unknown, not a guessed value).
            daemon._vg36c_baseline_at_start()
            daemon._vg36c_trace_tick(214190)
            self.assertEqual(
                self._events(daemon, "autosave_request_initial"), [])
            self.assertEqual(
                self._events(daemon, "autosave_request_flipped"), [])
            # And a missing client degrades the same way.
            daemon.client = None
            daemon._vg36c_trace_tick(214191)
            daemon._vg36c_baseline_at_start()
            self.assertEqual(
                self._events(daemon, "autosave_request_initial"), [])
            self._close(daemon)

    def _drive_tick(self, daemon, calls):
        """Run one full _planner_tick with every external touch
        stubbed (same shape as TickTimingTests._drive_tick), so
        the trace wiring inside _planner_tick is exercised with
        no game and no RPC beyond the fake client."""
        import dfagent_harness.daemon as daemon_mod

        class _FakePlanner:
            ticks = 3

            def tick(self, *args, **kwargs):
                calls.append(1)
                return [{"ok": True}]

        daemon.planner = _FakePlanner()
        daemon._compute_trading = lambda state: {}
        daemon._record_snapshot = lambda state: None
        daemon._manager_present = lambda: True
        daemon._derive_sites = lambda state: []
        daemon._derive_dig_site = lambda state: None
        daemon._derive_gather_box = lambda state: None
        daemon._diagnose_suspended_jobs = lambda state, recent_events=None: None
        daemon._sweep_traps = lambda state: None
        daemon._check_goals = lambda state: None
        daemon._quicksave_if_due = lambda: None
        state = {"status": {"year_tick": 214190}}

        def fake_paused_read(client, fn, restore=False):
            return state

        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True,
                              "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.ui.fort_loaded",
                           return_value=True), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=fake_paused_read), \
                mock.patch.object(daemon_mod, "get_paused",
                                  return_value=False):
            daemon._planner_tick()

    def test_planner_tick_runs_trace_before_collect(self):
        # The trace runs inside _planner_tick (before the collect
        # and any dialog handling): a full driven tick with the
        # flag true journals the initial value exactly once.
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(flag=True)
            daemon, _ = self._daemon(tmp, client)
            daemon.poller = mock.Mock()
            daemon.poller.last_state = {
                "status": {"year": 125, "year_tick": 214190}}
            calls = []
            self._drive_tick(daemon, calls)
            self.assertEqual(len(calls), 1)
            initial = self._events(daemon, "autosave_request_initial")
            self.assertEqual(len(initial), 1)
            self.assertIn("initial value: true", initial[0]["detail"])
            # The game tick rides the journal row: it comes from
            # the poller's last state (a property, not a method),
            # so a wrong access here would land tick=None.
            self.assertEqual(initial[0]["tick"],
                             absolute_tick(125, 214190))
            self._close(daemon)

    def test_planner_tick_survives_dead_rpc_in_trace(self):
        # A dead RPC inside the trace must not fail the tick: the
        # planner still runs once and the tick still completes.
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(flag=False, fail_all=True)
            daemon, _ = self._daemon(tmp, client)
            daemon.poller = mock.Mock()
            daemon.poller.last_state = None
            calls = []
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self._drive_tick(daemon, calls)
            self.assertEqual(len(calls), 1)
            self.assertRegex(out.getvalue(), r"tick 3 done")
            self.assertEqual(
                self._events(daemon, "autosave_request_initial"), [])
            self._close(daemon)


class TestVG36eSaveDirFallback(unittest.TestCase):
    """VG-36e: the failure-path save-dir resolver falls back to
    the last-known save dir when DF is dead, never to the bare
    "region2". Crash-6 row 8848 carried the mtime of the stale
    migrated region2/world.sav (1795807341.0744312), not the
    pinned region2-00125-04-12/world.sav; the same stale mtime
    reappeared in fall-19 row 10354 and fall-20 row 11123.
    Offline proof bar: a failure-path sample taken while DF is
    dead reports the pinned save's mtime (or absent if the
    pinned save is gone), never the stale region2 mtime."""

    _PINNED = "region2-00125-04-12"
    _STALE_MTIME_NS = 1795807341074431200  # crash-6 row 8848
    _PINNED_MTIME_NS = 1796073297000000000

    def _daemon_with_saves(self, tmp, client):
        """Daemon over a fake df dir holding BOTH saves: the
        stale bare region2/world.sav (migrated, crash-6 mtime)
        and the pinned region2-00125-04-12/world.sav."""
        df_dir = Path(tmp) / "df"
        stale = df_dir / "data" / "save" / "region2" / "world.sav"
        stale.parent.mkdir(parents=True)
        stale.write_bytes(b"stale")
        os.utime(stale, ns=(self._STALE_MTIME_NS,
                            self._STALE_MTIME_NS))
        pinned = (df_dir / "data" / "save" / self._PINNED
                  / "world.sav")
        pinned.parent.mkdir(parents=True)
        pinned.write_bytes(b"pinned")
        os.utime(pinned, ns=(self._PINNED_MTIME_NS,
                             self._PINNED_MTIME_NS))
        daemon = Daemon(config=DaemonConfig(df_dir=str(df_dir)),
                        state_dir=Path(tmp) / "state")
        daemon.client = client
        daemon.planner = mock.Mock()
        daemon.planner.ticks = 3
        return daemon, df_dir, stale, pinned

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _events(self, daemon, kind=None):
        events = list(reversed(daemon.journal.recent_events()))
        if kind is not None:
            return [e for e in events if e["kind"] == kind]
        return events

    def test_alive_reports_pinned_save_not_stale_region2(self):
        # DF alive, fort loaded from the pinned save: the
        # snapshot stats the pinned world.sav, and the live
        # read refreshes the last-known dir.
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(flag=False,
                                 save_dir=self._PINNED)
            daemon, _df, stale, pinned = \
                self._daemon_with_saves(tmp, client)
            daemon._vg36c_baseline_at_start()
            mtime, backups = daemon._vg36c_snapshot_save_dir()
            self.assertEqual(mtime, pinned.stat().st_mtime)
            self.assertNotEqual(mtime, stale.stat().st_mtime)
            self.assertIn(self._PINNED, backups)
            self.assertEqual(daemon._vg36c_save_dir, self._PINNED)
            self._close(daemon)

    def test_dead_with_baseline_reports_pinned_save(self):
        # DF dies after the baseline: the snapshot keeps
        # reporting the pinned save's mtime (no spurious
        # save_dir_changed either — the dir did not move).
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(flag=False,
                                 save_dir=self._PINNED)
            daemon, _df, stale, pinned = \
                self._daemon_with_saves(tmp, client)
            daemon._vg36c_baseline_at_start()
            client.fail_all = True
            mtime, backups = daemon._vg36c_snapshot_save_dir()
            self.assertEqual(mtime, pinned.stat().st_mtime)
            self.assertNotEqual(mtime, stale.stat().st_mtime)
            daemon._vg36c_trace_tick(214190)
            self.assertEqual(
                self._events(daemon, "save_dir_changed"), [])
            self._close(daemon)

    def test_dead_with_baseline_and_pinned_save_gone_is_absent(self):
        # DF dead and the pinned save itself destroyed (the
        # crash-6 shape): the snapshot reports absent, not the
        # stale region2 mtime — and the trace journals the move
        # to absent honestly.
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(flag=False,
                                 save_dir=self._PINNED)
            daemon, _df, _stale, pinned = \
                self._daemon_with_saves(tmp, client)
            daemon._vg36c_baseline_at_start()
            client.fail_all = True
            pinned.unlink()
            mtime, _backups = daemon._vg36c_snapshot_save_dir()
            self.assertIsNone(mtime)
            daemon._vg36c_trace_tick(214190)
            changed = self._events(daemon, "save_dir_changed")
            self.assertEqual(len(changed), 1)
            self.assertIn("absent", changed[0]["detail"])
            self._close(daemon)

    def test_dead_with_no_baseline_reports_absent_not_stale(self):
        # The crash-6 regression, bare: DF dead before any
        # baseline, a stale region2/world.sav on disk — the
        # resolver has no dir to fall back to, so the snapshot
        # is absent, never the stale mtime.
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(fail_all=True)
            daemon, _df, stale, _pinned = \
                self._daemon_with_saves(tmp, client)
            self.assertIsNone(daemon._vg36c_resolve_save_dir())
            self.assertEqual(daemon._vg36c_snapshot_save_dir(),
                             (None, frozenset()))
            self.assertNotEqual(stale.stat().st_mtime, None)
            daemon._vg36c_baseline_at_start()
            baseline = self._events(daemon, "save_dir_baseline")
            self.assertEqual(len(baseline), 1)
            self.assertIn("mtime absent", baseline[0]["detail"])
            self._close(daemon)

    def test_resolve_malformed_input_table(self):
        # Malformed-input rule: the resolver parses untrusted
        # Lua output, so every malformed shape degrades to the
        # last-known dir (or None), never raises, never guesses
        # a dir the game did not name. The probe-guard fix: a
        # live read is accepted when it names a real dir under
        # the save root (region2, region2-*, gen2-*), so the
        # accepted cases have their dirs created below and the
        # missing-dir cases really test absence.
        cases = [
            # (raw Lua output, last-known, expected)
            ("region2-00125-04-12", None, "region2-00125-04-12"),
            ("  region2-00125-04-12  \n", None,
             "region2-00125-04-12"),
            ("foo\nregion2-00125-04-12", None,
             "region2-00125-04-12"),
            ("region2", "region2-00125-04-12", "region2"),
            # The S2 fort dir does not start with "region" and
            # resolves by existence.
            ("gen2-region7-00332-01-15", None,
             "gen2-region7-00332-01-15"),
            ("", "region2-00125-04-12", "region2-00125-04-12"),
            ("   ", "region2-00125-04-12", "region2-00125-04-12"),
            (None, "region2-00125-04-12", "region2-00125-04-12"),
            ("notaregion", "region2-00125-04-12",
             "region2-00125-04-12"),
            ("REGION2", "region2-00125-04-12",
             "region2-00125-04-12"),
            ("region2 extra", "region2-00125-04-12",
             "region2-00125-04-12"),
            # A name that names no dir on disk is not a save
            # dir, even when it looks like one — nor is a path
            # escaping the save root.
            ("gen2-region7-00332-99-99", "region2-00125-04-12",
             "region2-00125-04-12"),
            ("../region2", "region2-00125-04-12",
             "region2-00125-04-12"),
            ("a/b", "region2-00125-04-12",
             "region2-00125-04-12"),
            ("", None, None),
            (None, None, None),
            ("notaregion", None, None),
        ]
        for raw, last_known, expected in cases:
            with self.subTest(raw=repr(raw),
                              last_known=last_known):
                with tempfile.TemporaryDirectory() as tmp:
                    tmp = Path(tmp)
                    # Dirs a live read may legitimately return:
                    # the bare region2, the pinned region2-*,
                    # and the S2 gen2 fort dir. Anything else a
                    # case names is absent by design, so the
                    # missing-dir cases really test absence.
                    save_root = tmp / "df" / "data" / "save"
                    for name in ("region2", "region2-00125-04-12",
                                 "gen2-region7-00332-01-15"):
                        (save_root / name).mkdir(parents=True)
                    daemon = Daemon(
                        config=DaemonConfig(
                            df_dir=str(tmp / "df")),
                        state_dir=tmp / "state")
                    daemon.client = _FlagClient(save_dir=raw)
                    daemon._vg36c_save_dir = last_known
                    self.assertEqual(
                        daemon._vg36c_resolve_save_dir(), expected)
                    self._close(daemon)

    def test_resolve_rejects_save_dir_name_that_is_a_file(self):
        # A name that exists as a file, not a dir, is not a save
        # dir — the resolver falls back to last-known, never
        # watches the file.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            save_root = tmp / "df" / "data" / "save"
            save_root.mkdir(parents=True)
            (save_root / "region2").write_bytes(b"not a dir")
            daemon = Daemon(
                config=DaemonConfig(df_dir=str(tmp / "df")),
                state_dir=tmp / "state")
            daemon.client = _FlagClient(save_dir="region2")
            daemon._vg36c_save_dir = self._PINNED
            self.assertEqual(daemon._vg36c_resolve_save_dir(),
                             self._PINNED)
            self._close(daemon)

    def test_resolve_rpc_failure_falls_back_to_last_known(self):
        # run_lua raising (dead RPC) is the crash-6 shape: the
        # last-known dir survives, and with none known the
        # answer is None, not "region2".
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(
                config=DaemonConfig(df_dir=str(Path(tmp) / "df")),
                state_dir=Path(tmp) / "state")
            daemon.client = _FlagClient(fail_all=True)
            self.assertIsNone(daemon._vg36c_resolve_save_dir())
            daemon._vg36c_save_dir = self._PINNED
            self.assertEqual(daemon._vg36c_resolve_save_dir(),
                             self._PINNED)
            daemon.client = None
            self.assertEqual(daemon._vg36c_resolve_save_dir(),
                             self._PINNED)
            self._close(daemon)

    def _drive_failing_tick(self, daemon, focus, exc):
        out = io.StringIO()
        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True, "focus": focus}), \
                mock.patch(
                    "dfagent_harness.dialogs.advance",
                    side_effect=exc), \
                contextlib.redirect_stdout(out):
            daemon._planner_tick()
        return out.getvalue()

    def test_failure_row_carries_pinned_mtime_when_df_dead(self):
        # The crash-6 row 8848 shape, end to end: baseline
        # while DF is alive, DF dies, the advance fails — the
        # dialog_advance_failed row carries the pinned save's
        # mtime and the flag reads unknown, never the stale
        # region2 mtime.
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(flag=False,
                                 save_dir=self._PINNED)
            daemon, _df, stale, pinned = \
                self._daemon_with_saves(tmp, client)
            daemon.poller = mock.Mock()
            daemon.poller.last_state = None
            daemon._at_depot_caravan = lambda: None
            daemon._trading_cache = {}
            daemon._vg36c_baseline_at_start()
            client.fail_all = True
            err = AdvanceStepError(
                "is_blocking:tick_after",
                TransportError("connection closed by server"))
            self._drive_failing_tick(daemon, "textviewer", err)
            events = [e for e in daemon.journal.recent_events()
                      if e["kind"] == "dialog_advance_failed"]
            self.assertEqual(len(events), 1, events)
            detail = events[0]["detail"]
            self.assertIn("flag=unknown", detail)
            self.assertIn(
                f"world.sav mtime={pinned.stat().st_mtime}",
                detail)
            self.assertNotIn(str(stale.stat().st_mtime), detail)
            daemon.planner.tick.assert_not_called()
            self._close(daemon)

    def test_failure_row_absent_when_df_dead_with_no_baseline(self):
        # Same failure, no baseline ever taken: the row reports
        # the save absent even though the stale region2/world.sav
        # sits on disk — the stale mtime must not leak in.
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(fail_all=True)
            daemon, _df, stale, _pinned = \
                self._daemon_with_saves(tmp, client)
            daemon.poller = mock.Mock()
            daemon.poller.last_state = None
            daemon._at_depot_caravan = lambda: None
            daemon._trading_cache = {}
            self._drive_failing_tick(
                daemon, "textviewer", RuntimeError("boom"))
            events = [e for e in daemon.journal.recent_events()
                      if e["kind"] == "dialog_advance_failed"]
            self.assertEqual(len(events), 1, events)
            detail = events[0]["detail"]
            self.assertIn("flag=unknown", detail)
            self.assertIn("world.sav mtime=absent", detail)
            self.assertNotIn(str(stale.stat().st_mtime), detail)
            self._close(daemon)

    def test_fort_ended_row_carries_pinned_mtime_when_df_dead(self):
        # The fall-19/20 shape: DF dead at fort_ended time, the
        # pinned save still on disk — the fort_ended row carries
        # the pinned mtime, not the stale region2 one.
        with tempfile.TemporaryDirectory() as tmp:
            client = _FlagClient(flag=False,
                                 save_dir=self._PINNED)
            daemon, _df, stale, pinned = \
                self._daemon_with_saves(tmp, client)
            daemon._vg36c_baseline_at_start()
            client.fail_all = True
            fired = daemon._handle_fort_ended(
                "export_region", "export_region", 214190)
            self.assertTrue(fired)
            ended = [e for e in daemon.journal.recent_events()
                     if e["kind"] == "fort_ended"]
            self.assertEqual(len(ended), 1, ended)
            detail = ended[0]["detail"]
            self.assertIn(
                f"world.sav=present (mtime "
                f"{pinned.stat().st_mtime})", detail)
            self.assertNotIn(str(stale.stat().st_mtime), detail)
            self._close(daemon)

class TestDialogAdvanceFailureDetail(unittest.TestCase):
    """VG-36d change A (daemon side): the dialog_advance_failed
    journal row names the failing inner step and carries the
    autosave_request flag + save-dir sample taken AT the failure
    point — not the per-tick trace value."""

    def _daemon(self, tmp, client, df_dir):
        daemon = Daemon(config=DaemonConfig(df_dir=str(df_dir)),
                        state_dir=Path(tmp) / "state")
        daemon.client = client
        daemon.poller = mock.Mock()
        daemon.poller.last_state = None
        daemon.planner = mock.Mock()
        daemon.planner.ticks = 3
        daemon._at_depot_caravan = lambda: None
        daemon._trading_cache = {}
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _failed(self, daemon, kind="dialog_advance_failed"):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def _drive_failing_tick(self, daemon, focus, exc):
        out = io.StringIO()
        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True, "focus": focus}), \
                mock.patch(
                    "dfagent_harness.dialogs.advance",
                    side_effect=exc), \
                contextlib.redirect_stdout(out):
            daemon._planner_tick()
        return out.getvalue()

    def test_failure_names_step_flag_and_mtime(self):
        # The RPC server is still alive at the failure point: the
        # flag sample reads false and world.sav exists, so the
        # detail carries both — the discriminator the VG-36
        # investigation needs (a false flag means DF died during
        # the advance, not before it).
        with tempfile.TemporaryDirectory() as tmp:
            df_dir = Path(tmp) / "df"
            save = df_dir / "data" / "save" / "region2"
            save.mkdir(parents=True)
            (save / "world.sav").write_bytes(b"x")
            daemon = self._daemon(tmp, _FlagClient(flag=False), df_dir)
            err = AdvanceStepError(
                "is_blocking:tick_after",
                TransportError("connection closed by server while "
                               "reading 8 bytes (0 received)"))
            printed = self._drive_failing_tick(
                daemon, "textviewer", err)
            events = self._failed(daemon)
            self.assertEqual(len(events), 1, events)
            detail = events[0]["detail"]
            self.assertIn(
                "focus 'textviewer': is_blocking:tick_after: "
                "connection closed by server", detail)
            self.assertIn("flag=false", detail)
            self.assertIn("world.sav mtime=", detail)
            self.assertNotIn("mtime=absent", detail)
            self.assertIn("space_fallbacks=0", detail)
            self.assertIn(
                "dialog advance failed: focus 'textviewer': "
                "is_blocking:tick_after:", printed)
            daemon.planner.tick.assert_not_called()
            self._close(daemon)

    def test_failure_flag_unknown_when_df_dead(self):
        # DF is already dead at the failure point: every RPC read
        # fails, so the flag reads unknown and the save dir is
        # absent — and a plain (step-less) exception prints with
        # no step segment.
        with tempfile.TemporaryDirectory() as tmp:
            df_dir = Path(tmp) / "df"
            daemon = self._daemon(
                tmp, _FlagClient(fail_all=True), df_dir)
            self._drive_failing_tick(
                daemon, "textviewer", RuntimeError("boom"))
            events = self._failed(daemon)
            self.assertEqual(len(events), 1, events)
            detail = events[0]["detail"]
            self.assertIn("focus 'textviewer': boom", detail)
            self.assertNotIn("is_blocking:", detail)
            self.assertIn("flag=unknown", detail)
            self.assertIn("world.sav mtime=absent", detail)
            self._close(daemon)


class TestFormatDialogAdvanceFailure(unittest.TestCase):
    """Malformed-input table (repo rule, AGENTS.md) for the
    VG-36d journal-detail builder: it formats untrusted inputs
    (focus string, exception, flag sample, mtime), so every
    malformed shape must degrade, never raise."""

    def test_malformed_input_table(self):
        step_err = AdvanceStepError(
            "is_blocking:tick_after",
            TransportError("connection closed"))
        plain = RuntimeError("boom")
        non_str_step = RuntimeError("boom")
        non_str_step.step = 123
        cases = [
            # (focus, exc, flag, mtime, fallbacks, must-contain,
            #  must-not-contain)
            ("textviewer", step_err, False, 1764567890.0, 0,
             ["focus 'textviewer': is_blocking:tick_after: "
              "connection closed", "flag=false",
              "world.sav mtime=1764567890.0", "space_fallbacks=0"],
             []),
            ("textviewer", step_err, True, 1764567890, None,
             ["flag=true", "world.sav mtime=1764567890"],
             ["space_fallbacks"]),
            ("textviewer", plain, None, None, None,
             ["focus 'textviewer': boom", "flag=unknown",
              "world.sav mtime=absent"],
             ["is_blocking:", "space_fallbacks"]),
            (None, plain, "true", "yesterday", "3",
             ["focus None: boom", "flag=unknown",
              "world.sav mtime=absent"],
             ["space_fallbacks"]),
            (123, "not-an-exception", 1, True, 0,
             ["focus 123: not-an-exception", "flag=unknown",
              "world.sav mtime=absent", "space_fallbacks=0"],
             []),
            ("textviewer", None, False, 0.0, None,
             ["focus 'textviewer': None", "flag=false",
              "world.sav mtime=0.0"],
             []),
            ("textviewer", non_str_step, False, None, None,
             ["focus 'textviewer': boom", "flag=false"],
             ["123: boom"]),
        ]
        for focus, exc, flag, mtime, fb, yes, no in cases:
            with self.subTest(focus=repr(focus), exc=repr(exc)):
                detail = format_dialog_advance_failure(
                    focus, exc, flag, mtime, space_fallbacks=fb)
                for fragment in yes:
                    self.assertIn(fragment, detail, detail)
                for fragment in no:
                    self.assertNotIn(fragment, detail, detail)

    def test_vg51_game_tick_and_last_report(self):
        # The VG-51 failure row carries the last known tick (the
        # advance never got to read one) and the newest bus report
        # text (the textviewer's text when the game-side capture
        # never ran). Both are optional and degrade on malformed
        # input, never raise.
        step_err = AdvanceStepError(
            "is_blocking:tick_after:entry",
            TransportError("connection closed"))
        report = ("Dastot Thimshurushat, Ghostly Brewer batters "
                  "Logem Uzolònul, expedition leader.")
        detail = format_dialog_advance_failure(
            "textviewer", step_err, False, 1764567890.0,
            space_fallbacks=0, game_tick=52399870,
            last_report=report)
        self.assertIn("last_known_tick=52399870", detail)
        self.assertIn(f"last_bus_report={report!r}", detail)
        # A long report is truncated at 200 chars.
        long_report = "x" * 250
        detail = format_dialog_advance_failure(
            "textviewer", step_err, False, 1764567890.0,
            last_report=long_report)
        self.assertIn("… (truncated)", detail)
        self.assertIn("x" * 200, detail)
        self.assertNotIn("x" * 201, detail)
        # Malformed new params are omitted, never raised.
        for tick, rep in [(None, None), ("52399870", 123),
                          (True, ""), (52399870.5, None)]:
            detail = format_dialog_advance_failure(
                "textviewer", step_err, False, 1764567890.0,
                game_tick=tick, last_report=rep)
            self.assertNotIn("last_known_tick", detail, detail)
            self.assertNotIn("last_bus_report", detail, detail)
        # And a plain call (no VG-51 params) has neither segment.
        detail = format_dialog_advance_failure(
            "textviewer", step_err, False, 1764567890.0)
        self.assertNotIn("last_known_tick", detail)
        self.assertNotIn("last_bus_report", detail)

    def test_vg51_followup_entry_paused(self):
        # The VG-51 follow-up failure row carries the paused_read
        # entry pause state: True (game paused at entry — a
        # "restore" death was the comparison read), False (game
        # running at entry — a "restore" death was the restore's
        # SetPauseState write). A non-bool omits the segment.
        step_err = AdvanceStepError(
            "is_blocking:tick_after:restore",
            TransportError("connection closed"))
        for value, fragment in [(True, "entry_paused=true"),
                                (False, "entry_paused=false")]:
            detail = format_dialog_advance_failure(
                "textviewer", step_err, False, 1764567890.0,
                game_tick=52399870, entry_paused=value)
            self.assertIn(fragment, detail, detail)
            self.assertIn("last_known_tick=52399870", detail)
        for value in [None, "yes", 1, 0]:
            detail = format_dialog_advance_failure(
                "textviewer", step_err, False, 1764567890.0,
                entry_paused=value)
            self.assertNotIn("entry_paused", detail, detail)


class TestDialogAdvanceKillSwitch(unittest.TestCase):
    """VG-36d change B: config dialog_advance=False skips
    dialogs.advance entirely (one dialog_blocked journal row per
    focus); True (the default) runs it."""

    def _daemon(self, tmp, **cfg_kw):
        cfg = DaemonConfig(**cfg_kw)
        daemon = Daemon(config=cfg, state_dir=Path(tmp))
        daemon.client = object()
        daemon.poller = mock.Mock()
        daemon.poller.last_state = None
        daemon.planner = mock.Mock()
        daemon._at_depot_caravan = lambda: None
        daemon._trading_cache = {}
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _blocked(self, daemon):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == "dialog_blocked"]

    def _drive_tick(self, daemon, focus, advance_mock):
        out = io.StringIO()
        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True, "focus": focus}), \
                mock.patch(
                    "dfagent_harness.dialogs.advance",
                    advance_mock), \
                contextlib.redirect_stdout(out):
            daemon._planner_tick()
        return out.getvalue()

    def test_config_round_trip(self):
        cfg = DaemonConfig.from_dict({"dialog_advance": False})
        self.assertFalse(cfg.dialog_advance)
        self.assertTrue(DaemonConfig().dialog_advance)
        with tempfile.TemporaryDirectory() as tmp:
            save_config(Path(tmp), cfg)
            self.assertFalse(load_config(Path(tmp)).dialog_advance)

    def test_flag_off_skips_advance_and_journals_once_per_focus(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            advance_mock = mock.Mock(
                side_effect=AssertionError(
                    "advance must not run with the kill-switch off"))
            printed = self._drive_tick(
                daemon, "textviewer", advance_mock)
            advance_mock.assert_not_called()
            blocked = self._blocked(daemon)
            self.assertEqual(len(blocked), 1, blocked)
            self.assertIn("dialog advance disabled by config",
                          blocked[0]["detail"])
            self.assertIn("textviewer", blocked[0]["detail"])
            self.assertIn("tick skipped", blocked[0]["detail"])
            self.assertIn("dialog advance disabled by config",
                          printed)
            # Same focus again: no second row (once per focus).
            self._drive_tick(daemon, "textviewer", advance_mock)
            self.assertEqual(len(self._blocked(daemon)), 1)
            # A new focus journals again.
            self._drive_tick(daemon, "announcelist", advance_mock)
            blocked = self._blocked(daemon)
            self.assertEqual(len(blocked), 2, blocked)
            self.assertIn("announcelist", blocked[0]["detail"])
            # The tick is skipped: the planner never runs, the
            # loop is not stopped.
            daemon.planner.tick.assert_not_called()
            self.assertFalse(daemon._loop_paused)
            self._close(daemon)

    def test_flag_on_runs_advance(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self.assertTrue(daemon.config.dialog_advance)
            advance_mock = mock.Mock(return_value={
                "ok": False, "blocked_by": "textviewer",
                "reason": "refused in test"})
            self._drive_tick(daemon, "textviewer", advance_mock)
            advance_mock.assert_called_once()
            blocked = self._blocked(daemon)
            self.assertEqual(len(blocked), 1, blocked)
            # The normal refusal row, not the kill-switch row.
            self.assertIn("refused in test", blocked[0]["detail"])
            self.assertNotIn("disabled by config",
                             blocked[0]["detail"])
            daemon.planner.tick.assert_not_called()
            self._close(daemon)


class TestDialogAdvanceNoUnpause(unittest.TestCase):
    """VG-36c change C: the dialog advance never unpauses the game.

    is_blocking detects "blocked" by comparing the game tick across
    two planner ticks (the daemon stores the tick the advance read
    and passes it back as prev_tick), and a dismiss whose removal
    is still pending returns dismiss_pending — the tick is skipped
    but the game IS unpaused at the tick's end, so the marked
    screen's removal lands and the next tick verifies it. No live
    game needed: dialogs.advance is mocked, only the daemon
    plumbing is exercised."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(df_dir=str(Path(tmp) / "df")),
                        state_dir=Path(tmp))
        daemon.client = object()
        daemon.poller = mock.Mock()
        daemon.poller.last_state = None
        daemon.planner = mock.Mock()
        daemon._at_depot_caravan = lambda: None
        daemon._trading_cache = {}
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _drive_tick(self, daemon, focus, advance_mock):
        out = io.StringIO()
        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True, "focus": focus}), \
                mock.patch(
                    "dfagent_harness.dialogs.advance",
                    advance_mock), \
                contextlib.redirect_stdout(out):
            daemon._planner_tick()
        return out.getvalue()

    def _ok_advance(self, tick):
        def _run(client, **kwargs):
            _run.kwargs = kwargs
            return {"ok": True, "cleared": [], "blocked_by": None,
                    "reason": "clock advancing; no blocking modal",
                    "game_over": False, "tick": tick}
        _run.kwargs = None
        return _run

    def test_baseline_threaded_across_ticks(self):
        # Tick 1 (no baseline): advance gets prev_tick=None, and
        # the tick it read is stored under this focus.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            run = self._ok_advance(51609700)
            self._drive_tick(daemon, "textviewer", run)
            self.assertIsNone(run.kwargs["prev_tick"])
            self.assertEqual(daemon._dialog_tick_focus, "textviewer")
            self.assertEqual(daemon._dialog_tick_value, 51609700)
            # Tick 2, same focus: the stored tick is passed back.
            run2 = self._ok_advance(51609700)
            self._drive_tick(daemon, "textviewer", run2)
            self.assertEqual(run2.kwargs["prev_tick"], 51609700)
            self.assertEqual(daemon._dialog_tick_value, 51609700)
            # Tick 3, a different focus: focus mismatch reads as
            # no baseline (a tick read under another screen says
            # nothing about this one).
            run3 = self._ok_advance(51609750)
            self._drive_tick(daemon, "announcelist", run3)
            self.assertIsNone(run3.kwargs["prev_tick"])
            self.assertEqual(daemon._dialog_tick_focus, "announcelist")
            self.assertEqual(daemon._dialog_tick_value, 51609750)
            self._close(daemon)

    def test_baseline_cleared_on_playable_screen(self):
        # A dwarfmode/Default tick clears the baseline, so the next
        # modal — even with the same focus string as an old one —
        # is a first sighting.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._drive_tick(daemon, "textviewer",
                             self._ok_advance(51609700))
            self.assertEqual(daemon._dialog_tick_value, 51609700)
            advance_mock = mock.Mock(
                side_effect=AssertionError(
                    "advance must not run on a playable screen"))
            self._drive_tick(daemon, "dwarfmode/Default", advance_mock)
            advance_mock.assert_not_called()
            self.assertIsNone(daemon._dialog_tick_focus)
            self.assertIsNone(daemon._dialog_tick_value)
            run = self._ok_advance(51609800)
            self._drive_tick(daemon, "textviewer", run)
            self.assertIsNone(run.kwargs["prev_tick"])
            self._close(daemon)

    def test_stale_baseline_reads_as_no_baseline(self):
        # A baseline older than the max age cannot be from the
        # immediately-previous tick (skipped tick, restart, focus
        # that changed and came back): it is discarded.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._dialog_tick_focus = "textviewer"
            daemon._dialog_tick_value = 51609700
            daemon._dialog_tick_at = time.monotonic() - 120.0
            run = self._ok_advance(51609800)
            self._drive_tick(daemon, "textviewer", run)
            self.assertIsNone(run.kwargs["prev_tick"])
            self._close(daemon)

    def test_malformed_stored_baseline_and_tick_degrade(self):
        # Malformed-input table for the baseline plumbing: a
        # non-int stored value reads as no baseline, and a
        # non-int tick in the advance result stores nothing —
        # never a guessed tick, never a raise.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._dialog_tick_focus = "textviewer"
            daemon._dialog_tick_value = "51609700"
            daemon._dialog_tick_at = time.monotonic()
            run = self._ok_advance(51609800)
            self._drive_tick(daemon, "textviewer", run)
            self.assertIsNone(run.kwargs["prev_tick"])
            # A malformed tick in the result stores nothing.
            daemon._dialog_tick_focus = None
            daemon._dialog_tick_value = None
            bad = self._ok_advance("not-a-tick")
            self._drive_tick(daemon, "textviewer", bad)
            self.assertIsNone(daemon._dialog_tick_value)
            self.assertIsNone(daemon._dialog_tick_focus)
            self._close(daemon)

    def test_dismiss_pending_skips_tick_but_still_unpauses(self):
        # The crux of change C: a pending dismiss skips decide/act
        # (never act through a dialog) but STILL unpauses at the
        # tick's end — without that unpause the marked screen
        # would never be removed and every tick would re-dismiss
        # it forever. The baseline is stored, so the next tick
        # compares against this read.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            audit = {"focus": "textviewer",
                     "focus_before": "textviewer",
                     "focus_after": "textviewer",
                     "dismissed": True, "removed": None,
                     "screen": "viewscreen_textviewerst"}

            def _pending(client, **kwargs):
                _pending.kwargs = kwargs
                return {"ok": False, "cleared": [audit],
                        "blocked_by": "textviewer",
                        "reason": "dismiss of 'textviewer' marked "
                                  "for removal; verified next tick "
                                  "(no unpause — VG-36c)",
                        "game_over": False, "dismiss_pending": True,
                        "tick": 51609700}

            _pending.kwargs = None
            sets = []
            with mock.patch(
                    "dfagent_harness.daemon.get_paused",
                    return_value=True), \
                    mock.patch(
                        "dfagent_harness.daemon.set_paused",
                        side_effect=lambda c, p, send_space=True:
                        sets.append((p, send_space))):
                printed = self._drive_tick(daemon, "textviewer",
                                           _pending)
            self.assertIsNone(_pending.kwargs["prev_tick"])
            daemon.planner.tick.assert_not_called()
            # The tick-end unpause ran: set_paused(False) once,
            # with send_space=False (VG-46 — the dismiss-pending
            # path unpauses while the textviewer may still be
            # held, so no Space may be sent into it).
            self.assertEqual(sets, [(False, False)])
            self.assertIn("verified next tick", printed)
            # The baseline was stored for the next tick.
            self.assertEqual(daemon._dialog_tick_focus, "textviewer")
            self.assertEqual(daemon._dialog_tick_value, 51609700)
            # Journal: the dismiss is recorded, but no
            # dialog_blocked row — a pending dismiss is not a
            # refusal.
            kinds = [e["kind"]
                     for e in daemon.journal.recent_events()]
            self.assertIn("dialog_dismissed", kinds)
            self.assertNotIn("dialog_blocked", kinds)
            detail = [e["detail"]
                      for e in daemon.journal.recent_events()
                      if e["kind"] == "dialog_dismissed"][0]
            self.assertIn("pending (verified next tick)", detail)
            self._close(daemon)

    def test_pending_then_verified_next_tick(self):
        # Two-tick sequence: tick 1 dismisses (pending, unpause);
        # tick 2 the screen is gone, the focus is playable, the
        # baseline is cleared, and the planner runs.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            audit = {"focus": "textviewer",
                     "focus_before": "textviewer",
                     "focus_after": "textviewer",
                     "dismissed": True, "removed": None,
                     "screen": "viewscreen_textviewerst"}

            def _pending(client, **kwargs):
                return {"ok": False, "cleared": [audit],
                        "blocked_by": "textviewer",
                        "reason": "dismiss marked; verified next tick",
                        "game_over": False, "dismiss_pending": True,
                        "tick": 51609700}

            with mock.patch(
                    "dfagent_harness.daemon.get_paused",
                    return_value=True), \
                    mock.patch(
                        "dfagent_harness.daemon.set_paused"):
                self._drive_tick(daemon, "textviewer", _pending)
            daemon.planner.tick.assert_not_called()
            self.assertEqual(daemon._dialog_tick_value, 51609700)
            # Tick 2: playable screen — advance never runs, the
            # baseline clears. (The planner would run the full
            # tick here; asserting only the advance/baseline half
            # keeps this test offline — the full tick needs a
            # collect, covered by the existing planner tests.)
            advance_mock = mock.Mock(
                side_effect=AssertionError("advance must not run"))
            self._drive_tick(daemon, "dwarfmode/Default", advance_mock)
            advance_mock.assert_not_called()
            self.assertIsNone(daemon._dialog_tick_value)
            self._close(daemon)


class _VG46Bool:
    """Minimal SingleBool stand-in for the VG-46 stub client."""

    def __init__(self, value):
        self.Value = value


class _VG46PauseToggleClient:
    """Stub DFHackClient where SetPauseState never sticks and one
    Space keypress toggles the pause flag (the real game's
    behaviour). A reintroduced Space would make the flag stick,
    so the no-Space test would fail on its _Fail assertion as
    well as on the PassKeyboardEvent count — never silently pass."""

    def __init__(self, paused=True):
        self.paused = paused
        self.calls = []
        self._space_sent = False

    def call(self, method, msg, output_cls=None, **kwargs):
        self.calls.append(method)
        if method == "GetPauseState":
            return _VG46Bool(self.paused), ""
        if method == "SetPauseState":
            return None, ""
        if method == "PassKeyboardEvent":
            if not self._space_sent:
                self._space_sent = True
                self.paused = not self.paused
            return None, ""
        raise AssertionError(f"unexpected RPC {method!r}")


class TestUnpauseAtTickEndNoSpace(unittest.TestCase):
    """VG-46: _unpause_at_tick_end never sends Space.

    The tick-end unpause runs after the dialog advance returns,
    while a textviewer can still be held (dismiss-pending) or a
    fresh announcement can have arrived — a force-pause textviewer
    is exactly where SetPauseState(False) is known not to stick.
    It passes send_space=False (VG-42 shape), so a refused
    unpause reaches the LP-17 detector as a clean refusal: counted
    below threshold, captured + dismissed at threshold, and the
    exception still propagates when the resolve does not clear
    it — with no keypress sent into the modal first."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(df_dir=str(Path(tmp) / "df")),
                        state_dir=Path(tmp))
        daemon.client = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def test_unpause_passes_send_space_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            recorded = []

            def fake_set(client, paused, send_space=True):
                recorded.append((paused, send_space))

            with mock.patch("dfagent_harness.daemon.get_paused",
                            return_value=True), \
                mock.patch("dfagent_harness.daemon.set_paused",
                           side_effect=fake_set):
                daemon._unpause_at_tick_end()
            self.assertEqual(recorded, [(False, False)])
            self.assertEqual(daemon._popup_detector.counter.count, 0)
            self._close(daemon)

    def test_unpause_skipped_when_already_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch("dfagent_harness.daemon.get_paused",
                            return_value=False), \
                mock.patch("dfagent_harness.daemon.set_paused") \
                    as fake_set:
                daemon._unpause_at_tick_end()
            fake_set.assert_not_called()
            self.assertEqual(daemon._popup_detector.counter.count, 0)
            self._close(daemon)

    def test_loop_paused_never_touches_pause(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._loop_paused = True
            with mock.patch("dfagent_harness.daemon.get_paused",
                            side_effect=AssertionError(
                                "loop-paused tick must not read pause")), \
                mock.patch("dfagent_harness.daemon.set_paused") \
                    as fake_set:
                daemon._unpause_at_tick_end()
            fake_set.assert_not_called()
            self._close(daemon)

    def test_refused_unpause_counts_and_propagates_below_threshold(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            fail = actions._Fail("verification",
                                 "pause flag did not stick")
            with mock.patch("dfagent_harness.daemon.get_paused",
                            return_value=True), \
                mock.patch("dfagent_harness.daemon.set_paused",
                           side_effect=fail), \
                mock.patch.object(
                    daemon, "_resolve_announcement_popup") as resolve:
                with self.assertRaises(actions._Fail):
                    daemon._unpause_at_tick_end()
            resolve.assert_not_called()
            self.assertEqual(daemon._popup_detector.counter.count, 1)
            self._close(daemon)

    def test_refused_unpause_at_threshold_resolves_and_returns(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._popup_detector.counter.count = 2
            fail = actions._Fail("verification",
                                 "pause flag did not stick")
            with mock.patch("dfagent_harness.daemon.get_paused",
                            return_value=True), \
                mock.patch("dfagent_harness.daemon.set_paused",
                           side_effect=fail), \
                mock.patch.object(
                    daemon, "_resolve_announcement_popup",
                    return_value=True) as resolve:
                daemon._unpause_at_tick_end()
            resolve.assert_called_once_with()
            self.assertEqual(daemon._popup_detector.counter.count, 3)
            self._close(daemon)

    def test_refused_unpause_at_threshold_unresolved_propagates(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._popup_detector.counter.count = 2
            fail = actions._Fail("verification",
                                 "pause flag did not stick")
            with mock.patch("dfagent_harness.daemon.get_paused",
                            return_value=True), \
                mock.patch("dfagent_harness.daemon.set_paused",
                           side_effect=fail), \
                mock.patch.object(
                    daemon, "_resolve_announcement_popup",
                    return_value=False) as resolve:
                with self.assertRaises(actions._Fail):
                    daemon._unpause_at_tick_end()
            resolve.assert_called_once_with()
            self.assertEqual(daemon._popup_detector.counter.count, 3)
            self._close(daemon)

    def test_success_resets_counter(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._popup_detector.counter.count = 2
            with mock.patch("dfagent_harness.daemon.get_paused",
                            return_value=True), \
                mock.patch("dfagent_harness.daemon.set_paused",
                           return_value=False):
                daemon._unpause_at_tick_end()
            self.assertEqual(daemon._popup_detector.counter.count, 0)
            self._close(daemon)

    def test_refused_unpause_sends_no_space_with_real_set_paused(self):
        # REAL set_paused against the toggle stub: the flag will
        # not stick and one Space would toggle it — but the
        # tick-end unpause passes send_space=False, so the LP-17
        # detector counts a clean refusal and no keypress is sent.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _VG46PauseToggleClient(paused=True)
            daemon.client = client
            before = actions.space_fallback_count()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with self.assertRaises(actions._Fail) as caught:
                    daemon._unpause_at_tick_end()
            self.assertIn("did not stick", str(caught.exception))
            self.assertEqual(actions.space_fallback_count(), before)
            self.assertEqual(client.calls.count("PassKeyboardEvent"),
                             0)
            self.assertEqual(daemon._popup_detector.counter.count, 1)
            self._close(daemon)


class TestUnpauseAtTickEndVg46SpaceRetry(unittest.TestCase):
    """VG-46 Space retry: the post-reload flake has NO live popup,
    so LP-17 can never capture it — the tick-end unpause retries
    once per tick with Space, but ONLY when the focus is
    dwarfmode/Default AND no live popup can be up: either the
    reports section provably holds no announcement, or its newest
    announcement is provably STALE (older than the current game
    clock — a live popup freezes the clock at its firing tick).
    A wrong focus, an unreadable reports section, or an
    unreadable game clock must still fail loudly with no keypress
    — the VG-42 hole stays closed there. A FRESH announcement
    blocks the Space retry too, but it is a live-popup candidate,
    not the flake: the LP-17 capture/dismiss path is attempted
    AT ONCE instead of waiting for the counter threshold, so a
    real popup on its first tick recovers the tick — and the tick
    fails loudly only when the resolve does not clear it. At most
    VG46_MAX_SPACE_RETRIES consecutive failed Space retries per
    episode, then loud failure with no further Space. Every retry
    decision (fired / blocked + which input blocked it) is
    printed AND journalled as a ``vg46_guard`` event, so a
    blocked guard never again declines silently."""

    _EMPTY_REPORTS = {"announcements": [], "announcement_count": 0}
    # A FRESH langur interruption (age 0 against the patched
    # clock): the true live-popup shape — the retry must block.
    _LANGUR_TEXT = ("Iden Lisatkikrost, Farmer cancels : Interrupted "
                    "by a gray langur.")
    _POPUP_REPORTS = {"announcements": [
        {"text": _LANGUR_TEXT, "year": 333, "time": 38539}],
        "announcement_count": 1}
    # The live post-reload shape (journal daemon_events rows
    # 847/851/855/856): 20 stale entries — a yak birth, skill
    # gains, a brew cancel — newest the langur interruption fired
    # at 333/38539, first observed at tick 38790 (age 251). No
    # popup was up for any of them: the game ran on past every
    # firing tick.
    _STALE_20_REPORTS = {"announcements": [
        {"text": "A yak calf has been born.",
         "year": 333, "time": 38100},
        *[{"text": f"A dwarf has gained a skill ({i}).",
           "year": 333, "time": 38101 + i} for i in range(17)],
        {"text": "Needs unrotten DRINK_MAT-producing plants",
         "year": 333, "time": 38538},
        {"text": _LANGUR_TEXT, "year": 333, "time": 38539}],
        "announcement_count": 20}

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(df_dir=str(Path(tmp) / "df")),
                        state_dir=Path(tmp))
        daemon.client = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _guard(self, focus="dwarfmode/Default", reports=None,
               read_reports_error=None, now=(333, 38790)):
        """Patch the VG-46 guard reads; returns the (focus_patch,
        reports_patch, clock_patch) context managers to nest.
        ``now`` is the patched game clock (year, year_tick); None
        patches it unreadable."""

        focus_patch = mock.patch(
            "dfagent_harness.dialogs.current_focus",
            return_value=focus)
        if read_reports_error is not None:
            reports_patch = mock.patch(
                "dfagent_harness.announcement_popup.read_reports",
                side_effect=read_reports_error)
        else:
            reports_patch = mock.patch(
                "dfagent_harness.announcement_popup.read_reports",
                return_value=(self._EMPTY_REPORTS if reports is None
                              else reports))
        clock_patch = mock.patch(
            "dfagent_harness.daemon._read_game_date",
            return_value=now)
        return focus_patch, reports_patch, clock_patch

    def test_flake_recovered_by_one_space_retry(self):
        # Reproduces the flake offline: the flag does not stick
        # on the send_space=False attempt, reports are empty, and
        # the single Space retry recovers — no daemon_error, no
        # counted LP-17 failure.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            recorded = []
            fail = actions._Fail("verification",
                                 "pause flag did not stick")

            def fake_set(client, paused, send_space=True):
                recorded.append((paused, send_space))
                if not send_space:
                    raise fail
                return False

            focus_patch, reports_patch, clock_patch = self._guard()
            with mock.patch("dfagent_harness.daemon.get_paused",
                            return_value=True), \
                mock.patch("dfagent_harness.daemon.set_paused",
                           side_effect=fake_set), \
                focus_patch, reports_patch, clock_patch:
                daemon._unpause_at_tick_end()
            self.assertEqual(recorded, [(False, False), (False, True)])
            self.assertEqual(daemon._popup_detector.counter.count, 0)
            self.assertEqual(daemon._vg46_space_retries, 0)
            self._close(daemon)

    def test_flake_recovered_with_real_set_paused(self):
        # REAL set_paused against the toggle stub: the flag will
        # not stick without Space, and exactly one Space (down +
        # up) toggles it so the retry sticks.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _VG46PauseToggleClient(paused=True)
            daemon.client = client
            before = actions.space_fallback_count()
            focus_patch, reports_patch, clock_patch = self._guard()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with focus_patch, reports_patch, clock_patch:
                    daemon._unpause_at_tick_end()
            self.assertEqual(actions.space_fallback_count(), before + 1)
            self.assertEqual(client.calls.count("PassKeyboardEvent"), 2)
            self.assertEqual(daemon._popup_detector.counter.count, 0)
            self.assertEqual(daemon._vg46_space_retries, 0)
            self._close(daemon)

    def test_reports_nonempty_fails_loudly_no_space(self):
        # VG-42 case: the newest announcement is FRESH (age 0
        # against the patched clock — the true live-popup shape),
        # so a popup may be up — no Space is sent. The LP-17
        # resolve is attempted AT ONCE (a fresh announcement is
        # a live-popup candidate, not the flake); when it does
        # not clear the popup the _Fail still propagates.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _VG46PauseToggleClient(paused=True)
            daemon.client = client
            before = actions.space_fallback_count()
            focus_patch, reports_patch, clock_patch = self._guard(
                reports=self._POPUP_REPORTS, now=(333, 38539))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with self.assertRaises(actions._Fail) as caught, \
                    focus_patch, reports_patch, clock_patch, \
                    mock.patch.object(
                        daemon, "_resolve_announcement_popup",
                        return_value=False) as resolve:
                    daemon._unpause_at_tick_end()
            self.assertIn("did not stick", str(caught.exception))
            self.assertEqual(actions.space_fallback_count(), before)
            self.assertEqual(client.calls.count("PassKeyboardEvent"), 0)
            self.assertEqual(daemon._popup_detector.counter.count, 1)
            resolve.assert_called_once_with()
            self.assertIn("dfh vg46", buf.getvalue())
            self.assertIn("fresh-announcement", buf.getvalue())
            guard_rows = [e for e in daemon.journal.recent_events()
                          if e["kind"] == "vg46_guard"]
            self.assertEqual(len(guard_rows), 1)
            self.assertIn("fresh-announcement",
                          guard_rows[0]["detail"])
            self.assertIn("newest age 0 ticks",
                          guard_rows[0]["detail"])
            self.assertIn("clock 333/38539", guard_rows[0]["detail"])
            # The journal tick column is the ABSOLUTE tick, not the
            # within-year tick (gate fix-up, 2026-12-04).
            self.assertEqual(guard_rows[0]["tick"],
                             absolute_tick(333, 38539))
            self._close(daemon)

    # The live 2026-12-04 tick-218906 shape (journal
    # daemon_events row 2903): Kib Rakustzim's strange-mood
    # claim at 334/218900, guard-time clock at most 334/218907
    # — newest age 6, fresh — so the Space retry blocked and
    # the tick failed loudly with the LP-17 counter still at 1.
    _MOOD_CLAIM_REPORTS = {"announcements": [
        {"text": "Kib Rakustzim, Carpenter withdraws from "
                 "society...",
         "year": 334, "time": 218700},
        {"text": "Kib Rakustzim has claimed a Carpenter's "
                 "Workshop.",
         "year": 334, "time": 218900}],
        "announcement_count": 3}

    def test_fresh_announcement_resolves_at_once_and_recovers(self):
        # Replays the live tick-218906 shape: the guard blocks
        # on the fresh mood claim, the LP-17 resolve is
        # attempted on the FIRST failure (not at threshold 3),
        # and when it clears the popup the tick recovers — no
        # daemon_error, no counted LP-17 failure left behind.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _VG46PauseToggleClient(paused=True)
            daemon.client = client
            before = actions.space_fallback_count()
            fail = actions._Fail("verification",
                                 "pause flag did not stick")

            def fake_set(client, paused, send_space=True):
                if not send_space:
                    raise fail
                return False

            def fake_resolve():
                # The real resolve resets the counter on
                # success (resolve_popup calls note_success).
                daemon._popup_detector.counter.note_success()
                return True

            focus_patch, reports_patch, clock_patch = self._guard(
                reports=self._MOOD_CLAIM_REPORTS, now=(334, 218906))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with mock.patch("dfagent_harness.daemon.get_paused",
                                return_value=True), \
                    mock.patch("dfagent_harness.daemon.set_paused",
                               side_effect=fake_set), \
                    focus_patch, reports_patch, clock_patch, \
                    mock.patch.object(
                        daemon, "_resolve_announcement_popup",
                        side_effect=fake_resolve) as resolve:
                    daemon._unpause_at_tick_end()
            # No Space was sent (the guard blocked it) and no
            # Enter either (the resolve is mocked here — its
            # real keypress is covered by test_announcement_popup).
            self.assertEqual(actions.space_fallback_count(), before)
            self.assertEqual(client.calls.count("PassKeyboardEvent"), 0)
            resolve.assert_called_once_with()
            self.assertEqual(daemon._popup_detector.counter.count, 0)
            self.assertEqual(daemon._vg46_space_retries, 0)
            self.assertIn("fresh-announcement", buf.getvalue())
            self.assertIn("newest age 6 ticks", buf.getvalue())
            guard_rows = [e for e in daemon.journal.recent_events()
                          if e["kind"] == "vg46_guard"]
            self.assertEqual(len(guard_rows), 1)
            self.assertIn("fresh-announcement",
                          guard_rows[0]["detail"])
            self.assertIn("newest age 6 ticks",
                          guard_rows[0]["detail"])
            self.assertIn("clock 334/218906", guard_rows[0]["detail"])
            # The journal tick column is the ABSOLUTE tick, not the
            # within-year tick (gate fix-up, 2026-12-04).
            self.assertEqual(guard_rows[0]["tick"],
                             absolute_tick(334, 218906))
            self._close(daemon)

    def test_fresh_announcement_unresolved_still_fails_loudly(self):
        # Same live shape, but the popup does not clear: the
        # _Fail still propagates after the at-once resolve
        # attempt — a stuck popup is a loud failure, never a
        # silent one.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _VG46PauseToggleClient(paused=True)
            daemon.client = client
            before = actions.space_fallback_count()
            fail = actions._Fail("verification",
                                 "pause flag did not stick")

            def fake_set(client, paused, send_space=True):
                if not send_space:
                    raise fail
                return False

            focus_patch, reports_patch, clock_patch = self._guard(
                reports=self._MOOD_CLAIM_REPORTS, now=(334, 218906))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with self.assertRaises(actions._Fail) as caught, \
                    mock.patch("dfagent_harness.daemon.get_paused",
                               return_value=True), \
                    mock.patch("dfagent_harness.daemon.set_paused",
                               side_effect=fake_set), \
                    focus_patch, reports_patch, clock_patch, \
                    mock.patch.object(
                        daemon, "_resolve_announcement_popup",
                        return_value=False) as resolve:
                    daemon._unpause_at_tick_end()
            self.assertIn("did not stick", str(caught.exception))
            self.assertEqual(actions.space_fallback_count(), before)
            self.assertEqual(client.calls.count("PassKeyboardEvent"), 0)
            self.assertEqual(daemon._popup_detector.counter.count, 1)
            resolve.assert_called_once_with()
            self._close(daemon)

    def test_stale_reports_fire_space_retry(self):
        # VG-46 follow-up: replays the live post-reload shape
        # (journal rows 847/851/855/856) — 20 stale entries, no
        # live popup — so the Space retry fires and the tick
        # recovers instead of failing loudly.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            recorded = []
            fail = actions._Fail("verification",
                                 "pause flag did not stick")

            def fake_set(client, paused, send_space=True):
                recorded.append((paused, send_space))
                if not send_space:
                    raise fail
                return False

            focus_patch, reports_patch, clock_patch = self._guard(
                reports=self._STALE_20_REPORTS)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with mock.patch("dfagent_harness.daemon.get_paused",
                                return_value=True), \
                    mock.patch("dfagent_harness.daemon.set_paused",
                               side_effect=fake_set), \
                    focus_patch, reports_patch, clock_patch:
                    daemon._unpause_at_tick_end()
            self.assertEqual(recorded, [(False, False), (False, True)])
            self.assertEqual(daemon._popup_detector.counter.count, 0)
            self.assertEqual(daemon._vg46_space_retries, 0)
            self.assertIn("dfh vg46", buf.getvalue())
            guard_rows = [e for e in daemon.journal.recent_events()
                          if e["kind"] == "vg46_guard"]
            self.assertEqual(len(guard_rows), 1)
            self.assertIn("fired", guard_rows[0]["detail"])
            self.assertIn("newest age 251 ticks",
                          guard_rows[0]["detail"])
            self.assertIn("clock 333/38790", guard_rows[0]["detail"])
            # The journal tick column is the ABSOLUTE tick, not the
            # within-year tick (gate fix-up, 2026-12-04).
            self.assertEqual(guard_rows[0]["tick"],
                             absolute_tick(333, 38790))
            self._close(daemon)

    def test_stale_reports_recovered_with_real_set_paused(self):
        # REAL set_paused against the toggle stub, on the live
        # 20-stale-entries shape: exactly one Space (down + up)
        # toggles the flag so the retry sticks.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _VG46PauseToggleClient(paused=True)
            daemon.client = client
            before = actions.space_fallback_count()
            focus_patch, reports_patch, clock_patch = self._guard(
                reports=self._STALE_20_REPORTS)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with focus_patch, reports_patch, clock_patch:
                    daemon._unpause_at_tick_end()
            self.assertEqual(actions.space_fallback_count(), before + 1)
            self.assertEqual(client.calls.count("PassKeyboardEvent"), 2)
            self.assertEqual(daemon._popup_detector.counter.count, 0)
            self.assertEqual(daemon._vg46_space_retries, 0)
            self.assertIn("dfh vg46", buf.getvalue())
            self._close(daemon)

    def test_stale_reports_clock_unreadable_fails_loudly_no_space(self):
        # Stale log, unreadable game clock: staleness cannot be
        # proven, so the guard fails safe — no Space, loud _Fail.
        # The block reason is not a fresh announcement, so the
        # LP-17 resolve is NOT attempted at once (below
        # threshold, it is only counted).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _VG46PauseToggleClient(paused=True)
            daemon.client = client
            before = actions.space_fallback_count()
            focus_patch, reports_patch, clock_patch = self._guard(
                reports=self._STALE_20_REPORTS, now=None)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with self.assertRaises(actions._Fail) as caught, \
                    focus_patch, reports_patch, clock_patch, \
                    mock.patch.object(
                        daemon, "_resolve_announcement_popup",
                        return_value=False) as resolve:
                    daemon._unpause_at_tick_end()
            self.assertIn("did not stick", str(caught.exception))
            self.assertEqual(actions.space_fallback_count(), before)
            self.assertEqual(client.calls.count("PassKeyboardEvent"), 0)
            self.assertEqual(daemon._popup_detector.counter.count, 1)
            resolve.assert_not_called()
            guard_rows = [e for e in daemon.journal.recent_events()
                          if e["kind"] == "vg46_guard"]
            self.assertEqual(len(guard_rows), 1)
            self.assertIn("clock-unreadable", guard_rows[0]["detail"])
            self._close(daemon)

    def test_wrong_focus_fails_loudly_no_space(self):
        # A non-map focus means some other screen is up: no Space,
        # even with empty reports. The block reason is not a fresh
        # announcement, so the LP-17 resolve is NOT attempted at
        # once (it would refuse on the focus anyway).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _VG46PauseToggleClient(paused=True)
            daemon.client = client
            before = actions.space_fallback_count()
            focus_patch, reports_patch, clock_patch = self._guard(
                focus="dwarfmode/UnitList")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with self.assertRaises(actions._Fail), \
                    focus_patch, reports_patch, clock_patch, \
                    mock.patch.object(
                        daemon, "_resolve_announcement_popup",
                        return_value=False) as resolve:
                    daemon._unpause_at_tick_end()
            self.assertEqual(actions.space_fallback_count(), before)
            self.assertEqual(client.calls.count("PassKeyboardEvent"), 0)
            self.assertEqual(daemon._popup_detector.counter.count, 1)
            resolve.assert_not_called()
            guard_rows = [e for e in daemon.journal.recent_events()
                          if e["kind"] == "vg46_guard"]
            self.assertEqual(len(guard_rows), 1)
            self.assertIn("blocked: focus", guard_rows[0]["detail"])
            self.assertIn("focus dwarfmode/UnitList",
                          guard_rows[0]["detail"])
            self._close(daemon)

    def test_reports_read_failure_fails_loudly_no_space(self):
        # An unreadable reports section is NOT an empty one: the
        # guard fails safe and no Space is sent. The block reason
        # is not a fresh announcement, so the LP-17 resolve is
        # NOT attempted at once.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _VG46PauseToggleClient(paused=True)
            daemon.client = client
            before = actions.space_fallback_count()
            focus_patch, reports_patch, clock_patch = self._guard(
                read_reports_error=RuntimeError("RPC dropped"))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with self.assertRaises(actions._Fail), \
                    focus_patch, reports_patch, clock_patch, \
                    mock.patch.object(
                        daemon, "_resolve_announcement_popup",
                        return_value=False) as resolve:
                    daemon._unpause_at_tick_end()
            self.assertEqual(actions.space_fallback_count(), before)
            self.assertEqual(client.calls.count("PassKeyboardEvent"), 0)
            self.assertEqual(daemon._popup_detector.counter.count, 1)
            resolve.assert_not_called()
            guard_rows = [e for e in daemon.journal.recent_events()
                          if e["kind"] == "vg46_guard"]
            self.assertEqual(len(guard_rows), 1)
            self.assertIn("reports-read-failed",
                          guard_rows[0]["detail"])
            self._close(daemon)

    def test_flag_sticks_first_try_reads_nothing_extra(self):
        # Negative case: no failure, so the guard never runs — no
        # focus probe, no reports read, no Space, no extra calls.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            recorded = []

            def fake_set(client, paused, send_space=True):
                recorded.append((paused, send_space))
                return False

            with mock.patch("dfagent_harness.daemon.get_paused",
                            return_value=True), \
                mock.patch("dfagent_harness.daemon.set_paused",
                           side_effect=fake_set), \
                mock.patch("dfagent_harness.dialogs.current_focus",
                           side_effect=AssertionError(
                               "guard must not run on success")) as focus, \
                mock.patch(
                    "dfagent_harness.announcement_popup.read_reports",
                    side_effect=AssertionError(
                        "guard must not run on success")) as reports:
                daemon._unpause_at_tick_end()
            self.assertEqual(recorded, [(False, False)])
            focus.assert_not_called()
            reports.assert_not_called()
            self.assertEqual(daemon._popup_detector.counter.count, 0)
            self.assertEqual(daemon._vg46_space_retries, 0)
            self._close(daemon)

    def test_space_retries_capped_then_loud(self):
        # A flag that genuinely will not stick: at most
        # VG46_MAX_SPACE_RETRIES Space retries per episode, then
        # the tick fails loudly with no further keypress — never
        # an unbounded retry loop.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            recorded = []
            fail = actions._Fail("verification",
                                 "pause flag did not stick")

            def fake_set(client, paused, send_space=True):
                recorded.append((paused, send_space))
                raise fail

            focus_patch, reports_patch, clock_patch = self._guard()
            with mock.patch("dfagent_harness.daemon.get_paused",
                            return_value=True), \
                mock.patch("dfagent_harness.daemon.set_paused",
                           side_effect=fake_set), \
                mock.patch.object(daemon, "_resolve_announcement_popup",
                                  return_value=False) as resolve, \
                focus_patch, reports_patch, clock_patch:
                for _ in range(4):
                    with self.assertRaises(actions._Fail):
                        daemon._unpause_at_tick_end()
            space_calls = [c for c in recorded if c[1] is True]
            self.assertEqual(VG46_MAX_SPACE_RETRIES, 3)
            self.assertEqual(len(space_calls), VG46_MAX_SPACE_RETRIES)
            self.assertEqual(daemon._vg46_space_retries,
                             VG46_MAX_SPACE_RETRIES)
            # The 4th tick sent no Space at all (budget spent).
            self.assertEqual(recorded[-1:], [(False, False)])
            # LP-17 still counted every failure and fired at
            # threshold (ticks 3 and 4).
            self.assertEqual(daemon._popup_detector.counter.count, 4)
            self.assertEqual(resolve.call_count, 2)
            # The 4th tick's guard decision is journalled with
            # its reason, so the spent budget is visible in the
            # record instead of silent — and the failed Space
            # retries are recorded as fired-but-unstuck, never
            # as blocked (a Space WAS sent on those ticks).
            guard_rows = [e for e in daemon.journal.recent_events()
                          if e["kind"] == "vg46_guard"]
            self.assertTrue(any("budget-spent" in e["detail"]
                                for e in guard_rows))
            self.assertTrue(any("fired but did not stick"
                                in e["detail"] for e in guard_rows))
            self.assertFalse(any("blocked: unknown" in e["detail"]
                                 for e in guard_rows))
            self._close(daemon)

    def test_success_resets_space_retry_budget(self):
        # One failed Space retry spends budget; the next tick's
        # sticking unpause resets it, so a later flake gets a
        # fresh budget instead of a permanently spent one.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            fail = actions._Fail("verification",
                                 "pause flag did not stick")
            calls = {"n": 0}

            def fake_set(client, paused, send_space=True):
                calls["n"] += 1
                if calls["n"] <= 2:
                    raise fail
                return False

            focus_patch, reports_patch, clock_patch = self._guard()
            with mock.patch("dfagent_harness.daemon.get_paused",
                            return_value=True), \
                mock.patch("dfagent_harness.daemon.set_paused",
                           side_effect=fake_set), \
                focus_patch, reports_patch, clock_patch:
                with self.assertRaises(actions._Fail):
                    daemon._unpause_at_tick_end()
            self.assertEqual(daemon._vg46_space_retries, 1)
            self.assertEqual(daemon._popup_detector.counter.count, 1)
            with mock.patch("dfagent_harness.daemon.get_paused",
                            return_value=True), \
                mock.patch("dfagent_harness.daemon.set_paused",
                           side_effect=fake_set), \
                focus_patch, reports_patch, clock_patch:
                daemon._unpause_at_tick_end()
            self.assertEqual(daemon._vg46_space_retries, 0)
            self.assertEqual(daemon._popup_detector.counter.count, 0)
            self._close(daemon)


class _BoxPopupClient:
    """Fake DFHack client with a BOX popup queue up (2026-12-04,
    artifact box): ``world.status.popups`` holds the queue, the
    focus is dwarfmode/Default, and the box does NOT force-pause
    — SetPauseState(False) sticks while one is up. An Enter pops
    the queue head when ``enter_closes`` is True; when False the
    box ignores it (the stuck-box case)."""

    def __init__(self, *texts, enter_closes=True):
        self.popups = [{"text": t, "color": 7, "bright": False}
                       for t in texts]
        self.enter_closes = enter_closes
        self.paused = True
        self.enters = 0

    def run_lua_json(self, code, timeout=None):
        if "world.status.popups" in code:
            return {"ok": True, "popups": self.popups,
                    "count": len(self.popups)}
        if "getCurFocus" in code:
            return {"ok": True, "focus": "dwarfmode/Default"}
        raise AssertionError(f"unexpected Lua: {code[:80]!r}")

    def call(self, method, request, response_cls=None, **_kw):
        if method == "GetPauseState":
            return _VG46Bool(self.paused), ""
        if method == "SetPauseState":
            self.paused = bool(request.Value)
            return None, ""
        if method == "PassKeyboardEvent":
            if request.sym == 13 and request.type == 2:
                self.enters += 1
                if self.popups and self.enter_closes:
                    self.popups.pop(0)
            return None, ""
        raise AssertionError(f"unexpected RPC: {method}")


class TestCheckBoxPopup(unittest.TestCase):
    """Box popup (artifact BOX, 2026-12-04): the daemon's
    per-tick check captures the box text into the journal + bus
    FIRST, then dismisses it with Enter, and a quiet tick is a
    single extra Lua read with no journal row and no keypress.
    A stuck box journals dialog_blocked once (deduped) and never
    raises — the box never blocks the clock, so unlike the
    dialog gate it must never skip the tick."""

    _BOX = ("Kib Rakustzim, Carpenter has created Kánakir Litast "
            "Tathtat, a almond wood hatch cover! He claims it as "
            "an heirloom in the name of the family ancestor "
            "Mistûm Worshiphalls. Press Enter to close window.")

    def _daemon(self, tmp, **cfg_kw):
        cfg = DaemonConfig(**cfg_kw)
        daemon = Daemon(config=cfg, state_dir=Path(tmp))
        daemon.poller = mock.Mock()
        daemon.poller.last_state = {"status": {"year_tick": 12345,
                                               "year": 335}}
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _kinds(self, daemon):
        return [e["kind"] for e in daemon.journal.recent_events()]

    def _of_kind(self, daemon, kind):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def test_box_captured_then_dismissed(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _BoxPopupClient(self._BOX)
            daemon.client = client
            published = []
            daemon.bus = mock.Mock()
            daemon.bus.publish = lambda ev: published.append(ev)
            daemon._check_box_popup()
            announced = self._of_kind(daemon, "world_announcement")
            self.assertEqual(len(announced), 1)
            self.assertEqual(announced[0]["tick"], 12345)
            self.assertIn("box popup", announced[0]["detail"])
            self.assertIn("Kánakir Litast Tathtat",
                          announced[0]["detail"])
            dismissed = self._of_kind(daemon, "dialog_dismissed")
            self.assertEqual(len(dismissed), 1)
            self.assertIn("box popup -> dwarfmode/Default",
                          dismissed[0]["detail"])
            # Capture precedes dismissal: recent_events is id
            # DESC, so the dismissal row is newer than the
            # capture row.
            self.assertEqual(self._kinds(daemon)[:2],
                             ["dialog_dismissed", "world_announcement"])
            # The bus carries the same full text, under the
            # boxpopup: dedup namespace.
            self.assertEqual(len(published), 1)
            self.assertEqual(published[0]["type"], "report")
            self.assertEqual(published[0]["data"]["text"], self._BOX)
            self.assertEqual(published[0]["dedup_key"],
                             f"boxpopup:{self._BOX}")
            self.assertEqual(client.enters, 1)
            self.assertEqual(client.popups, [])
            self._close(daemon)

    def test_quiet_tick_is_one_read_no_journal_no_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _BoxPopupClient()
            daemon.client = client
            daemon._check_box_popup()
            self.assertEqual(self._of_kind(daemon, "world_announcement"),
                             [])
            self.assertEqual(self._of_kind(daemon, "dialog_dismissed"),
                             [])
            self.assertEqual(self._of_kind(daemon, "dialog_blocked"),
                             [])
            self.assertEqual(client.enters, 0)
            self._close(daemon)

    def test_stuck_box_journals_blocked_once_and_never_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            client = _BoxPopupClient(self._BOX, enter_closes=False)
            daemon.client = client
            # First tick: the text is recorded, 3 Enters fail,
            # dialog_blocked journals once.
            daemon._check_box_popup()
            self.assertEqual(len(self._of_kind(daemon,
                                               "world_announcement")),
                             1)
            blocked = self._of_kind(daemon, "dialog_blocked")
            self.assertEqual(len(blocked), 1)
            self.assertIn("box popup stuck", blocked[0]["detail"])
            self.assertEqual(client.enters, 3)
            # Second tick: no re-record, no second blocked row,
            # no more Enters — the budget is spent, a human
            # decides. The check never raises, so the tick
            # continues underneath the stuck box.
            daemon._check_box_popup()
            self.assertEqual(len(self._of_kind(daemon,
                                               "world_announcement")),
                             1)
            self.assertEqual(len(self._of_kind(daemon,
                                               "dialog_blocked")), 1)
            self.assertEqual(client.enters, 3)
            self.assertEqual(client.popups[0]["text"], self._BOX)
            self._close(daemon)

    def test_capture_only_holds_box_and_journals_capture_once(self):
        # Kill-switch path (dialog_advance=false): the text is
        # captured and the box is deliberately left up — no Enter.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            client = _BoxPopupClient(self._BOX)
            daemon.client = client
            daemon._check_box_popup()
            captured = self._of_kind(daemon, "dialog_text_captured")
            self.assertEqual(len(captured), 1)
            self.assertIn("Kánakir Litast Tathtat", captured[0]["detail"])
            self.assertEqual(self._of_kind(daemon, "dialog_dismissed"),
                             [])
            self.assertEqual(client.enters, 0)
            self.assertEqual(len(client.popups), 1)
            # A second tick does not re-journal the same capture.
            daemon._check_box_popup()
            self.assertEqual(len(self._of_kind(
                daemon, "dialog_text_captured")), 1)
            self.assertEqual(client.enters, 0)
            self._close(daemon)


class _StopPauseClient:
    """Fake DFHack client with a pause flag, for the
    stop-pauses-game tests: SetPauseState sticks on the first
    try, so no Space fallback fires; every RPC call is
    recorded for assertions."""

    class _State:
        def __init__(self, value):
            self.Value = value

    def __init__(self, paused=False, focus="dwarfmode/Default",
                 fail_pause=False):
        self.paused = paused
        self.focus = focus
        self.fail_pause = fail_pause
        self.calls = []

    def call(self, method, request, response_type=None):
        self.calls.append(method)
        if method == "GetPauseState":
            return self._State(self.paused), ""
        if method == "SetPauseState":
            if self.fail_pause:
                raise TransportError("DF dead")
            self.paused = bool(request.Value)
            return None
        if method == "PassKeyboardEvent":
            return None
        raise AssertionError(f"unexpected RPC call {method!r}")

    def run_lua_json(self, code, timeout=None):
        return {"ok": True, "focus": self.focus}

    def close(self):
        pass


class TestFortEnded(unittest.TestCase):
    """VG-43 (capture) + LP-16 (handling): the kill-switch path
    captures a held textviewer's text, and any fort-ended signal
    journals ONE fort_ended event and stops the loop cleanly.

    No death is involved anywhere here: no unit_death event is
    published and the Store deaths table stays empty — the
    detector must not depend on a death (fall 17: Logem went
    insane, not dead)."""

    _CAPTURE = {"ok": True, "title": "  Withered  ",
                "page_filename": "data/announcement/end3",
                "text": "The fortress has fallen.",
                "line_count": 1, "static_page": True}

    def _daemon(self, tmp, **cfg_kw):
        cfg = DaemonConfig(**cfg_kw)
        daemon = Daemon(config=cfg, state_dir=Path(tmp))
        daemon.client = object()
        daemon.poller = mock.Mock()
        daemon.poller.last_state = None
        daemon.planner = mock.Mock()
        daemon._at_depot_caravan = lambda: None
        daemon._trading_cache = {}
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _kinds(self, daemon):
        return [e["kind"] for e in daemon.journal.recent_events()]

    def _of_kind(self, daemon, kind):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def _drive_tick(self, daemon, focus, advance_result="no-call",
                    capture="no-call",
                    save_snapshot=(1234.0, frozenset({"region2"}))):
        """One _planner_tick with a canned focus, advance result,
        textviewer capture, and VG-36c save-dir snapshot. The
        advance mock raises unless a result is given (these
        paths must not call dialogs.advance); the capture mock
        raises unless a capture is given (a non-textviewer focus
        must not call read_textviewer)."""
        if advance_result == "no-call":
            advance_mock = mock.Mock(side_effect=AssertionError(
                "advance must not run on this tick"))
        else:
            advance_mock = mock.Mock(return_value=advance_result)
        if capture == "no-call":
            capture_mock = mock.Mock(side_effect=AssertionError(
                "read_textviewer must not run on this tick"))
        else:
            capture_mock = mock.Mock(return_value=capture)
        out = io.StringIO()
        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True, "focus": focus}), \
                mock.patch("dfagent_harness.dialogs.advance",
                           advance_mock), \
                mock.patch("dfagent_harness.dialogs.read_textviewer",
                           capture_mock), \
                mock.patch.object(
                    daemon, "_vg36c_snapshot_save_dir",
                    return_value=save_snapshot), \
                contextlib.redirect_stdout(out):
            daemon._planner_tick()
        return out.getvalue(), advance_mock, capture_mock

    def test_kill_switch_captures_held_textviewer_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            _out, _adv, capture_mock = self._drive_tick(
                daemon, "textviewer", capture=self._CAPTURE)
            capture_mock.assert_called_once()
            captured = self._of_kind(daemon, "dialog_text_captured")
            self.assertEqual(len(captured), 1, captured)
            self.assertIn("Withered", captured[0]["detail"])
            self.assertIn("data/announcement/end3",
                          captured[0]["detail"])
            self.assertIn("The fortress has fallen.",
                          captured[0]["detail"])
            # A textviewer is not a fall: no fort_ended, the
            # loop is not stopped, the planner never runs.
            self.assertNotIn("fort_ended", self._kinds(daemon))
            self.assertFalse(daemon._loop_paused)
            daemon.planner.tick.assert_not_called()
            # Same focus again: no second capture (once per
            # focus, the _last_dialog_focus dedup) and no
            # second dialog_blocked row either.
            self._drive_tick(daemon, "textviewer",
                             capture=self._CAPTURE)
            capture_mock.assert_called_once()
            self.assertEqual(
                len(self._of_kind(daemon, "dialog_text_captured")),
                1)
            self.assertEqual(
                len(self._of_kind(daemon, "dialog_blocked")), 1)
            self._close(daemon)

    def test_kill_switch_non_textviewer_captures_reason_not_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            _out, _adv, capture_mock = self._drive_tick(
                daemon, "announcelist")
            # read_textviewer never runs for a non-textviewer.
            capture_mock.assert_not_called()
            captured = self._of_kind(daemon, "dialog_text_captured")
            self.assertEqual(len(captured), 1, captured)
            self.assertIn("not a textviewer", captured[0]["detail"])
            self.assertIn("announcelist", captured[0]["detail"])
            self.assertNotIn("The fortress has fallen.",
                             captured[0]["detail"])
            self.assertNotIn("fort_ended", self._kinds(daemon))
            self._close(daemon)

    def test_kill_switch_capture_failure_journals_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            out = io.StringIO()
            with mock.patch(
                    "dfagent_harness.ui.get_focus",
                    return_value={"ok": True,
                                  "focus": "textviewer"}), \
                    mock.patch("dfagent_harness.dialogs.advance",
                               mock.Mock(side_effect=AssertionError(
                                   "advance must not run"))), \
                    mock.patch(
                        "dfagent_harness.dialogs.read_textviewer",
                        side_effect=TransportError("DF died")), \
                    mock.patch.object(
                        daemon, "_vg36c_snapshot_save_dir",
                        return_value=(1234.0,
                                      frozenset({"region2"}))), \
                    contextlib.redirect_stdout(out):
                daemon._planner_tick()  # must not raise
            captured = self._of_kind(daemon, "dialog_text_captured")
            self.assertEqual(len(captured), 1, captured)
            self.assertIn("capture failed", captured[0]["detail"])
            self.assertIn("tick skipped", out.getvalue())
            self.assertNotIn("fort_ended", self._kinds(daemon))
            daemon.planner.tick.assert_not_called()
            self._close(daemon)

    def test_export_region_held_ends_fort_once_no_death_needed(self):
        # Fall 17, kill-switch shape: export_region held, no
        # dismiss, no unit_death, empty deaths table — the fort
        # still ends, once, and the loop stops.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            self.assertEqual(daemon.store.deaths(), [])
            self._drive_tick(
                daemon, "export_region",
                save_snapshot=(None, frozenset({"region2"})))
            ended = self._of_kind(daemon, "fort_ended")
            self.assertEqual(len(ended), 1, ended)
            self.assertIn("signal=export_region", ended[0]["detail"])
            self.assertIn("world.sav=absent", ended[0]["detail"])
            self.assertIn("no death required", ended[0]["detail"])
            self.assertTrue(daemon._loop_paused)
            self.assertTrue(daemon._fort_ended)
            daemon.planner.tick.assert_not_called()
            self.assertEqual(daemon.store.deaths(), [])
            self.assertNotIn("unit_death", self._kinds(daemon))
            # A second tick with the same focus journals no
            # second fort_ended row (dedup) and runs no tick.
            self._drive_tick(
                daemon, "export_region",
                save_snapshot=(None, frozenset({"region2"})))
            self.assertEqual(
                len(self._of_kind(daemon, "fort_ended")), 1)
            self._close(daemon)

    def test_title_after_loaded_fort_ends_fort(self):
        # Fall 17, end state: textviewer tick first (a fort is
        # loaded), then the title screen with world.sav gone.
        # No game_over row: the title signal is a daemon-local
        # stop, not the resurrection watcher's signal (which
        # needs an actually-cleared export_region).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            # The save is already gone on the first tick (the
            # transition was witnessed before this run, or on an
            # earlier tick): the baseline absorbs it silently, so
            # the title tick fires via title_no_fort, not via a
            # fresh present -> absent transition.
            absent = (None, frozenset({"region2-00125-04-12"}))
            self._drive_tick(daemon, "textviewer",
                             capture=self._CAPTURE,
                             save_snapshot=absent)
            self.assertTrue(daemon._fort_seen_loaded)
            self._drive_tick(daemon, "title", save_snapshot=absent)
            ended = self._of_kind(daemon, "fort_ended")
            self.assertEqual(len(ended), 1, ended)
            self.assertIn("signal=title_no_fort",
                          ended[0]["detail"])
            self.assertIn("focus='title'", ended[0]["detail"])
            self.assertNotIn("game_over", self._kinds(daemon))
            self.assertTrue(daemon._loop_paused)
            daemon.planner.tick.assert_not_called()
            self._close(daemon)

    def test_title_before_any_fort_is_a_skip_not_a_fall(self):
        # A title screen before any fort (daemon started while
        # DF loads, fresh title) with the save present is just
        # a skip — the loop is not stopped.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            self._drive_tick(daemon, "title")
            self.assertNotIn("fort_ended", self._kinds(daemon))
            self.assertFalse(daemon._loop_paused)
            self.assertFalse(daemon._fort_seen_loaded)
            self._close(daemon)

    def test_title_with_absent_save_and_no_backups_is_a_skip(self):
        # Title + world.sav absent but no fort seen and no dated
        # backups: no evidence a fort ever existed (fresh
        # install), so still just a skip.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            self._drive_tick(daemon, "title",
                             save_snapshot=(None, frozenset()))
            self.assertNotIn("fort_ended", self._kinds(daemon))
            self.assertFalse(daemon._loop_paused)
            self._close(daemon)

    def test_title_with_absent_save_and_backups_ends_fort(self):
        # Restart-after-a-fall: the daemon never saw the fort
        # loaded, but world.sav is absent while dated backups
        # remain — evidence a fort existed and is gone.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            self._drive_tick(
                daemon, "title",
                save_snapshot=(None, frozenset(
                    {"region2-00125-04-12"})))
            ended = self._of_kind(daemon, "fort_ended")
            self.assertEqual(len(ended), 1, ended)
            self.assertIn("signal=title_no_fort",
                          ended[0]["detail"])
            self.assertTrue(daemon._loop_paused)
            self._close(daemon)

    def test_world_sav_vanishing_mid_run_ends_fort(self):
        # The VG-36c watch's own signal, reused: the baseline
        # had world.sav, this tick's snapshot does not — the
        # save is gone, so the fort is gone, on any focus.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            daemon._vg36c_save_baseline = (
                1796073297.0, frozenset({"region2"}))
            self._drive_tick(
                daemon, "dwarfmode/Default",
                save_snapshot=(None, frozenset({"region2"})))
            ended = self._of_kind(daemon, "fort_ended")
            self.assertEqual(len(ended), 1, ended)
            self.assertIn("signal=world_sav_absent",
                          ended[0]["detail"])
            changed = self._of_kind(daemon, "save_dir_changed")
            self.assertEqual(len(changed), 1, changed)
            self.assertIn("absent", changed[0]["detail"])
            self.assertTrue(daemon._loop_paused)
            daemon.planner.tick.assert_not_called()
            self._close(daemon)

    def test_planner_loop_exits_after_fort_ended(self):
        # The loop must not keep waking to skip ticks forever:
        # after the fort-ended tick the planner thread exits.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(
                tmp, dialog_advance=False, planner_interval=0.01)
            with mock.patch(
                    "dfagent_harness.ui.get_focus",
                    return_value={"ok": True,
                                  "focus": "export_region"}), \
                    mock.patch("dfagent_harness.dialogs.advance",
                               mock.Mock(side_effect=AssertionError(
                                   "advance must not run"))), \
                    mock.patch(
                        "dfagent_harness.dialogs.read_textviewer",
                        mock.Mock(side_effect=AssertionError(
                            "read_textviewer must not run"))), \
                    mock.patch.object(
                        daemon, "_vg36c_snapshot_save_dir",
                        return_value=(None,
                                      frozenset({"region2"}))):
                thread = threading.Thread(
                    target=daemon._planner_loop, daemon=True)
                thread.start()
                thread.join(timeout=5)
                self.assertFalse(
                    thread.is_alive(),
                    "planner loop kept running after fort_ended")
            self.assertIn("fort_ended", self._kinds(daemon))
            daemon.planner.tick.assert_not_called()
            self._close(daemon)

    def test_stop_skips_quicksave_when_no_fort_loaded(self):
        # Fall 17's stop hung ~2 min on the stop-time quicksave
        # against the menu-state game. stop() now probes the
        # focus and skips the save entirely on a menu screen.
        import sqlite3

        class _FocusClient:
            def __init__(self, focus):
                self.focus = focus

            def run_lua_json(self, code, timeout=None):
                return {"ok": True, "focus": self.focus}

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(),
                            state_dir=Path(tmp))
            daemon.client = _FocusClient("title")
            daemon.planner = object()
            quicksave = mock.Mock(side_effect=AssertionError(
                "quicksave must not run with no fort loaded"))
            daemon._quicksave_if_due = quicksave
            daemon.stop()
            quicksave.assert_not_called()
            kinds = [row[0] for row in sqlite3.connect(
                str(Path(tmp) / "journal.db")).execute(
                    "SELECT kind FROM daemon_events")]
            self.assertIn("quicksave_skipped", kinds)
            self.assertIn("daemon_stopped", kinds)

    def test_stop_quicksaves_when_fort_loaded_and_when_unknown(self):
        # A loaded fort still gets its stop-time quicksave, and
        # a failed focus probe (unknown, not "no fort") still
        # attempts the save — _quicksave_if_due fails fast
        # against a dead game.
        import sqlite3

        class _FocusClient:
            def __init__(self, focus=None, fail=False):
                self.focus = focus
                self.fail = fail

            def run_lua_json(self, code, timeout=None):
                if self.fail:
                    raise TransportError("DF dead")
                return {"ok": True, "focus": self.focus}

            def close(self):
                pass

        for focus, fail in (("dwarfmode/Default", False),
                            (None, True)):
            with tempfile.TemporaryDirectory() as tmp:
                daemon = Daemon(config=DaemonConfig(),
                                state_dir=Path(tmp))
                daemon.client = _FocusClient(focus, fail)
                daemon.planner = object()
                quicksave = mock.Mock()
                daemon._quicksave_if_due = quicksave
                daemon.stop()
                quicksave.assert_called_once()
                _args, kwargs = quicksave.call_args
                self.assertTrue(kwargs["force"])
                # The stop budget caps the poll inside the
                # systemd stop window (TimeoutStopSec=180).
                self.assertLessEqual(kwargs["budget_s"], 165.0)
                self.assertGreater(kwargs["budget_s"], 0.0)
                kinds = [row[0] for row in sqlite3.connect(
                    str(Path(tmp) / "journal.db")).execute(
                        "SELECT kind FROM daemon_events")]
                self.assertNotIn("quicksave_skipped", kinds)

    def test_stop_logs_stop_phase_timings(self):
        # 2026-12-03: four stops were SIGKILLed at
        # TimeoutStopSec=120 with no quicksave outcome logged,
        # so the overrun could only be inferred after the fact.
        # stop() journals its entry and the stop-time quicksave
        # start, so a future overrun decomposes off the journal:
        # entry -> season record, record -> quicksave start
        # (fort probe), quicksave start -> outcome (poll).
        import sqlite3

        class _FocusClient:
            def run_lua_json(self, code, timeout=None):
                return {"ok": True, "focus": "dwarfmode/Default"}

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(),
                            state_dir=Path(tmp))
            daemon.client = _FocusClient()
            daemon.planner = object()
            daemon._quicksave_if_due = mock.Mock()
            daemon.stop()
            rows = list(sqlite3.connect(
                str(Path(tmp) / "journal.db")).execute(
                    "SELECT kind, detail FROM daemon_events "
                    "ORDER BY id"))
            stopping = [d for k, d in rows if k == "daemon_stopping"]
            self.assertEqual(len(stopping), 2)
            self.assertEqual(stopping[0], "graceful stop started")
            self.assertRegex(
                stopping[1],
                r"stop-time quicksave starting \(\d+\.\ds "
                r"after stop entry\)")
            self.assertIn("daemon_stopped",
                          [k for k, _d in rows])

    def test_stop_pauses_game(self):
        # dfh-stop-pauses-game: a stopped daemon must leave the
        # fort paused. The stop-time quicksave's own re-pause
        # does not cover this — it is skipped when the dated
        # backup already exists, and an in-flight tick's tail
        # can unpause after it (see the tick-tail test below).
        # stop() pauses the game itself, last, and journals
        # the pause. The quicksave is mocked here so the pause
        # is pinned independent of the save running.
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
            client = _StopPauseClient(paused=False)
            daemon.client = client
            daemon.planner = object()
            daemon._quicksave_if_due = mock.Mock()
            daemon.stop()
            self.assertTrue(client.paused)
            self.assertEqual(client.calls.count("SetPauseState"), 1)
            self.assertNotIn("PassKeyboardEvent", client.calls)
            kinds = [
                row[0]
                for row in sqlite3.connect(str(Path(tmp) / "journal.db")).execute(
                    "SELECT kind FROM daemon_events"
                )
            ]
            self.assertIn("daemon_paused", kinds)
            self.assertIn("daemon_stopped", kinds)
            # The loop-pause is in memory only: the next start
            # must resume playing, not resume loop-paused.
            self.assertTrue(daemon._loop_paused)
            self.assertFalse(daemon.config.loop_paused)

    def test_stop_joins_planner_and_tick_watch_threads(self):
        # GLM Tier 1: stop() owns the loop it stops — it joins the
        # planner + tick-watch threads before the quicksave, so no
        # in-flight tick can unpause the game after the stop-time
        # pause. Threads that exit on _stop are joined, not left
        # running past daemon_stopped.
        import sqlite3
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
            daemon.client = _StopPauseClient(paused=False)
            daemon.planner = object()
            daemon._quicksave_if_due = mock.Mock()
            daemon._planner_thread = threading.Thread(
                target=daemon._stop.wait, daemon=True)
            daemon._tick_watch_thread = threading.Thread(
                target=daemon._stop.wait, daemon=True)
            daemon._planner_thread.start()
            daemon._tick_watch_thread.start()
            daemon.stop()
            self.assertFalse(daemon._planner_thread.is_alive())
            self.assertFalse(daemon._tick_watch_thread.is_alive())
            kinds = [row[0] for row in sqlite3.connect(
                str(Path(tmp) / "journal.db")).execute(
                    "SELECT kind FROM daemon_events")]
            self.assertIn("daemon_stopped", kinds)

    def test_stop_join_timeout_is_bounded_and_journaled(self):
        # GLM Tier 1: a thread that ignores _stop (an in-flight
        # tick wedged on a dig wait) must not wedge the stop — the
        # join is bounded, the timeout is journaled, shutdown
        # continues. The module constants are patched small so the
        # test runs in milliseconds, not 65s.
        import sqlite3
        import threading
        import time

        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
            daemon.client = _StopPauseClient(paused=False)
            daemon.planner = object()
            daemon._quicksave_if_due = mock.Mock()
            daemon._planner_thread = threading.Thread(
                target=time.sleep, args=(30,), daemon=True)
            daemon._tick_watch_thread = threading.Thread(
                target=time.sleep, args=(30,), daemon=True)
            daemon._planner_thread.start()
            daemon._tick_watch_thread.start()
            started = time.monotonic()
            with mock.patch.object(
                    daemon, "_STOP_JOIN_PLANNER_S", 0.05), \
                    mock.patch.object(
                        daemon, "_STOP_JOIN_TICK_WATCH_S", 0.05):
                daemon.stop()
            self.assertLess(time.monotonic() - started, 5.0)
            rows = list(sqlite3.connect(
                str(Path(tmp) / "journal.db")).execute(
                    "SELECT kind, detail FROM daemon_events"))
            self.assertIn("daemon_stopped", [k for k, _d in rows])
            self.assertTrue(any(
                k == "daemon_error"
                and "planner thread did not exit within" in d
                for k, d in rows))
            self.assertTrue(any(
                k == "daemon_error"
                and "tick-watch thread did not exit within" in d
                for k, d in rows))

    def test_enqueue_never_waits_on_slow_writer(self):
        # LP-18 (supersedes GLM Tier 2's 120 s tick join): a
        # streaming runaway stalls only the diary queue. The
        # enqueue returns immediately while the writer is
        # wedged; releasing it lands the day once.
        import threading
        import time

        release = threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
            started = time.monotonic()
            with mock.patch(
                    "dfagent_harness.freeinference.FreeInferenceClient"), \
                    mock.patch(
                        "dfagent_harness.diary.write_ai_entry",
                        side_effect=lambda *a, **k:
                            release.wait(timeout=30)) as w:
                self.assertTrue(daemon._enqueue_diary_entry(
                    {"summary": {"date": "125-04-01",
                                 "date_words": "1st",
                                 "fort_name": "Test"}}))
                self.assertLess(time.monotonic() - started, 2.0)
                release.set()
                self.assertTrue(daemon._diary_drain(timeout=10))
            self.assertEqual(w.call_count, 1)
            daemon._stop_diary_worker()
            daemon.journal.close()
            daemon.store.close()

    def test_write_diary_entry_returns_on_fast_write(self):
        # The happy path: a prompt write returns, no timeout, the
        # client is constructed with the diary model.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
            with mock.patch(
                    "dfagent_harness.freeinference.FreeInferenceClient"
                    ) as client_cls, \
                    mock.patch(
                        "dfagent_harness.diary.write_ai_entry",
                        return_value=Path(tmp) / "diary.md") as w:
                daemon._write_diary_entry(
                    {"summary": {"date": "125-04-01"}})
            client_cls.assert_called_once_with("deepseek-v4-flash")
            w.assert_called_once()

    def test_stop_pause_failure_does_not_abort_shutdown(self):
        # Best-effort: a dead game must never wedge the stop.
        # The pause failure is journaled and daemon_stopped
        # still lands; the game is simply not paused.
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
            daemon.client = _StopPauseClient(paused=False, fail_pause=True)
            daemon.planner = object()
            daemon._quicksave_if_due = mock.Mock()
            daemon.stop()  # must not raise
            rows = list(
                sqlite3.connect(str(Path(tmp) / "journal.db")).execute(
                    "SELECT kind, detail FROM daemon_events"
                )
            )
            kinds = [k for k, _d in rows]
            self.assertIn("daemon_stopped", kinds)
            self.assertNotIn("daemon_paused", kinds)
            self.assertTrue(
                any(
                    k == "daemon_error" and "shutdown pause failed" in d
                    for k, d in rows
                )
            )

    def test_tick_end_unpause_skipped_while_loop_paused(self):
        # The shutdown pause sticks only because an in-flight
        # tick's tail checks _loop_paused first: with the loop
        # paused the tail must not touch the pause flag at all.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
            client = _StopPauseClient(paused=True)
            daemon.client = client
            daemon._loop_paused = True
            daemon._unpause_at_tick_end()
            self.assertTrue(client.paused)
            self.assertNotIn("SetPauseState", client.calls)
            # Contrast: with the loop running, the same tail
            # unpauses the game — this is the hole the shutdown
            # pause closes by setting _loop_paused first.
            daemon._loop_paused = False
            daemon._unpause_at_tick_end()
            self.assertFalse(client.paused)
            self.assertIn("SetPauseState", client.calls)
            self._close(daemon)

    def test_tick_end_unpause_rechecks_pause_under_lock(self):
        # The early check alone is racy: set_loop_paused(True)
        # sets the flag and THEN waits for daemon.lock to pause
        # the game. A tick that read the flag just before that
        # can take the lock first and unpause the game after the
        # pause request has already paused it — the paused loop
        # never runs again to re-pause it (the 2026-12-05 scratch
        # fort stayed unpaused ~40 min). Model the interleaving:
        # the flag becomes true at the moment the tick takes the
        # lock, i.e. after the early check and before get_paused.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
            client = _StopPauseClient(paused=True)
            daemon.client = client
            daemon._loop_paused = False
            lock = daemon.lock
            interleaved = []

            class _PauseArrivesBeforeLock:
                def __enter__(inner):
                    if not interleaved:
                        # set_loop_paused(True) has set the flag
                        # and is waiting for this lock.
                        interleaved.append(True)
                        daemon._loop_paused = True
                    return lock.__enter__()

                def __exit__(inner, *exc):
                    return lock.__exit__(*exc)

            daemon.lock = _PauseArrivesBeforeLock()
            daemon._unpause_at_tick_end()
            self.assertTrue(interleaved)
            self.assertTrue(client.paused)
            self.assertNotIn("SetPauseState", client.calls)
            self._close(daemon)

    def test_format_fort_ended_detail_malformed_inputs(self):
        # Malformed-input table for the fort_ended detail
        # builder: every row degrades to a string, never raises.
        cases = [
            (("export_region", "export_region", None, 228886),
             ["signal=export_region", "focus='export_region'",
              "world.sav=absent", "last game tick=228886",
              "no death required"]),
            (("title_no_fort", "title", 1796073297.0, None),
             ["signal=title_no_fort",
              "world.sav=present (mtime 1796073297.0)",
              "last game tick=unknown"]),
            ((None, None, None, None),
             ["signal=None", "focus=None", "world.sav=absent",
              "last game tick=unknown"]),
            ((123, {"weird": True}, True, True),
             ["signal=123", "focus={'weird': True}",
              "world.sav=absent", "last game tick=unknown"]),
            (("", "title", "123", "x"),
             ["signal=''", "world.sav=absent",
              "last game tick=unknown"]),
            (("world_sav_absent", "title", 0, 0),
             ["world.sav=present (mtime 0)", "last game tick=0"]),
        ]
        for args, musts in cases:
            detail = format_fort_ended_detail(*args)
            assert isinstance(detail, str), args
            for must in musts:
                assert must in detail, (args, detail)


class MenuStallTests(unittest.TestCase):
    """VG-50: a DFHack menu focus must not read as "no fort".

    Live 2026-12-01: the focus became dfhack/lua/hotkeys/menu and
    the daemon skipped every planner tick as "no fort loaded" for
    ~8 min while the world was loaded (GAMETYPE=0, 95 units). No
    journal row marked the stall. These tests prove the daemon
    side: a menu focus with a loaded world reaches dialogs.advance
    (not the no-fort skip), the stall journals a distinct
    menu_stalled row, and the next map-view tick resumes.
    """

    MENU = "dfhack/lua/hotkeys/menu"

    def _daemon(self, tmp, **config_kw):
        daemon = Daemon(config=DaemonConfig(**config_kw),
                        state_dir=Path(tmp))
        daemon.client = object()
        daemon.poller = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _kinds(self, daemon):
        return [e["kind"] for e in daemon.journal.recent_events()]

    def _detail(self, daemon, kind):
        for e in daemon.journal.recent_events():
            if e["kind"] == kind:
                return e["detail"]
        return None

    def _drive_menu_tick(self, daemon, world, advance_result):
        """One _planner_tick with the menu focus and a canned world
        probe. ``advance_result`` is the canned dialogs.advance
        return (None = advance must not run — patched to raise).
        Returns the advance mock."""
        import dfagent_harness.daemon as daemon_mod

        daemon.planner = mock.Mock()
        daemon._at_depot_caravan = lambda: None
        daemon._trading_cache = {}
        if advance_result is None:
            advance = mock.Mock(
                side_effect=AssertionError("advance must not run"))
        else:
            advance = mock.Mock(return_value=advance_result)
        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True, "focus": self.MENU}), \
                mock.patch("dfagent_harness.ui.fort_loaded_world",
                           return_value=world), \
                mock.patch("dfagent_harness.dialogs.advance", advance), \
                mock.patch.object(daemon_mod, "get_paused",
                                  return_value=False):
            daemon._planner_tick()
        return advance

    def _dismiss_pending(self):
        return {
            "ok": False,
            "cleared": [{"focus": self.MENU,
                         "focus_after": self.MENU,
                         "dismissed": True, "removed": None}],
            "blocked_by": self.MENU,
            "reason": "dismiss of 'dfhack/lua/hotkeys/menu' marked "
                      "for removal; verified next tick "
                      "(no unpause — VG-36c)",
            "game_over": False,
            "dismiss_pending": True,
            "tick": 394274}

    def test_menu_focus_with_loaded_world_reaches_advance(self):
        # (a) a hotkeys-menu focus with a loaded world reads as
        # fort loaded: the tick reaches dialogs.advance (not the
        # no-fort skip), the dismiss is journaled, and the stall
        # gets its own distinct menu_stalled row naming the focus.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                advance = self._drive_menu_tick(
                    daemon, True, self._dismiss_pending())
            self.assertEqual(advance.call_count, 1)
            self.assertNotIn("no fort loaded", out.getvalue())
            self.assertIn("dialog_dismissed", self._kinds(daemon))
            self.assertIn("menu_stalled", self._kinds(daemon))
            self.assertIn(self.MENU,
                          self._detail(daemon, "menu_stalled"))
            self.assertTrue(daemon._fort_seen_loaded)
            self.assertFalse(daemon.planner.tick.called)
            self._close(daemon)

    def test_menu_stall_journals_once_per_focus(self):
        # A second tick on the same menu journals no second
        # menu_stalled row — once per focus, not every tick.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._drive_menu_tick(daemon, True,
                                  self._dismiss_pending())
            self._drive_menu_tick(daemon, True,
                                  self._dismiss_pending())
            self.assertEqual(self._kinds(daemon).count("menu_stalled"),
                             1)
            self._close(daemon)

    def test_menu_focus_with_unloaded_world_skips(self):
        # The world probe says no world: the tick still skips via
        # the no-fort branch (advance never runs), but the stall
        # is journaled distinctly instead of a silent skip.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                advance = self._drive_menu_tick(daemon, False, None)
            self.assertEqual(advance.call_count, 0)
            self.assertIn("no fort loaded", out.getvalue())
            self.assertIn("menu_stalled", self._kinds(daemon))
            self.assertIn("not loaded",
                          self._detail(daemon, "menu_stalled"))
            self.assertFalse(daemon._fort_seen_loaded)
            self._close(daemon)

    def test_menu_focus_with_failed_world_probe_skips(self):
        # A failed probe is unknown, not "loaded": the tick skips
        # (advance never runs), and the stall row names the probe
        # failure.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            advance = self._drive_menu_tick(daemon, None, None)
            self.assertEqual(advance.call_count, 0)
            self.assertIn("menu_stalled", self._kinds(daemon))
            self.assertIn("failed",
                          self._detail(daemon, "menu_stalled"))
            self._close(daemon)

    def test_menu_focus_kill_switch_journals_stall(self):
        # With dialog_advance off, a menu focus with a loaded
        # world is held (advance never runs) and journals both
        # dialog_blocked and the distinct menu_stalled row.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, dialog_advance=False)
            advance = self._drive_menu_tick(daemon, True, None)
            self.assertEqual(advance.call_count, 0)
            kinds = self._kinds(daemon)
            self.assertIn("dialog_blocked", kinds)
            self.assertIn("menu_stalled", kinds)
            self._close(daemon)

    def test_menu_focus_refused_advance_journals_stall(self):
        # Advance ran but the menu dismiss failed: the
        # dialog_blocked row fires and so does the distinct
        # menu_stalled row.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            advance = self._drive_menu_tick(daemon, True, {
                "ok": False, "cleared": [],
                "blocked_by": self.MENU,
                "reason": "dismiss of 'dfhack/lua/hotkeys/menu' did "
                          "not remove the screen (dismissed=False, "
                          "removed=False)",
                "game_over": False, "tick": 394274})
            self.assertEqual(advance.call_count, 1)
            kinds = self._kinds(daemon)
            self.assertIn("dialog_blocked", kinds)
            self.assertIn("menu_stalled", kinds)
            self._close(daemon)

    def _drive_map_tick(self, daemon, calls):
        """One full _planner_tick on dwarfmode/Default with every
        external touch stubbed (mirrors TickTimingTests)."""
        import dfagent_harness.daemon as daemon_mod

        class _FakePlanner:
            ticks = 3

            def tick(self, *args, **kwargs):
                calls.append(1)
                return [{"ok": True}, {"ok": False}]

        daemon.planner = _FakePlanner()
        daemon._compute_trading = lambda state: {}
        daemon._record_snapshot = lambda state: None
        daemon._manager_present = lambda: True
        daemon._derive_sites = lambda state: []
        daemon._derive_dig_site = lambda state: None
        daemon._derive_gather_box = lambda state: None
        daemon._diagnose_suspended_jobs = lambda state, recent_events=None: None
        daemon._sweep_traps = lambda state: None
        daemon._check_goals = lambda state: None
        daemon._quicksave_if_due = lambda: None
        state = {"status": {"year_tick": 214190}}

        def fake_paused_read(client, fn, restore=False):
            return state

        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True,
                              "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.ui.fort_loaded",
                           return_value=True), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=fake_paused_read), \
                mock.patch.object(daemon_mod, "get_paused",
                                  return_value=False):
            daemon._planner_tick()

    def test_next_tick_on_map_view_resumes_and_resets_dedup(self):
        # (b) the next tick sees dwarfmode: the planner runs, and
        # the stall dedup resets so a later menu journals again.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._last_menu_stalled_focus = self.MENU
            calls = []
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self._drive_map_tick(daemon, calls)
            self.assertEqual(len(calls), 1)
            self.assertIsNone(daemon._last_menu_stalled_focus)
            self._close(daemon)


class FortLoadedNowTests(unittest.TestCase):
    """VG-50: _fort_loaded_now is world-based for menu foci."""

    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.client = object()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _check(self, daemon, focus, world):
        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True, "focus": focus}), \
                mock.patch("dfagent_harness.ui.fort_loaded_world",
                           return_value=world):
            return daemon._fort_loaded_now()

    def test_menu_focus_with_loaded_world_is_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self.assertEqual(
                self._check(daemon, "dfhack/lua/hotkeys/menu", True),
                (True, "dfhack/lua/hotkeys/menu"))
            self._close(daemon)

    def test_menu_focus_with_unloaded_world_is_not_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self.assertEqual(
                self._check(daemon, "dfhack/lua/hotkeys/menu", False),
                (False, "dfhack/lua/hotkeys/menu"))
            self._close(daemon)

    def test_menu_focus_with_failed_probe_is_not_loaded(self):
        # A failed world probe keeps the old (False) answer: the
        # focus probe itself succeeded, so this is not the
        # "unknown" case — and a menu-state game never processes
        # a save, so the stop-time quicksave stays skipped.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self.assertEqual(
                self._check(daemon, "dfhack/lua/hotkeys/menu", None),
                (False, "dfhack/lua/hotkeys/menu"))
            self._close(daemon)

    def test_title_never_probes_the_world(self):
        # Title genuinely means no fort: the world probe must not
        # even run (world-state reads during load are unsafe).
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            with mock.patch(
                    "dfagent_harness.ui.get_focus",
                    return_value={"ok": True, "focus": "title"}), \
                    mock.patch(
                        "dfagent_harness.ui.fort_loaded_world",
                        side_effect=AssertionError(
                            "world probe must not run on title")):
                self.assertEqual(daemon._fort_loaded_now(),
                                 (False, "title"))
            self._close(daemon)


class TestVG51ReportTextviewer(unittest.TestCase):
    """VG-51: a combat-report textviewer is captured, classified,
    and (when the clock is advancing with it up) ignored — the
    advance never engages it, so the tick read that dies when DF
    exits never runs on a report popup. The tick falls through to
    the full collect instead of returning. A game-over screen, a
    failed capture, a stalled clock, or a stale poller tick all
    engage the advance as before. No live game: dialogs.advance
    and the capture are mocked, only the daemon plumbing is
    exercised."""

    _REPORT = ("Dastot Thimshurushat, Ghostly Brewer batters Logem "
               "Uzolònul, expedition leader.")
    _REPORT_CAPTURE = {"ok": True, "title": "Combat Report",
                       "page_filename": None, "text": _REPORT,
                       "line_count": 1, "static_page": False}
    _GAMEOVER_CAPTURE = {"ok": True, "title": "  Withered  ",
                         "page_filename": "data/announcement/end3",
                         "text": "The fortress has fallen.",
                         "line_count": 1, "static_page": True}
    # Year 129, year_tick 387070 — the VG-51 live tick.
    _TICK = 52399870

    def _daemon(self, tmp, game_tick=_TICK):
        daemon = Daemon(config=DaemonConfig(df_dir=str(Path(tmp) / "df")),
                        state_dir=Path(tmp))
        daemon.client = object()
        daemon.poller = mock.Mock()
        daemon.poller.last_state = (
            {"status": {"year": 129, "year_tick": 387070}}
            if game_tick is not None else None)
        daemon.planner = mock.Mock()
        daemon._at_depot_caravan = lambda: None
        daemon._trading_cache = {}
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _drive_tick(self, daemon, focus, advance_mock,
                    capture=_REPORT_CAPTURE, capture_error=None):
        """Drive one _planner_tick with a canned capture result.
        The full collect is stubbed to ReadRefused (there is no
        game): the assertion for the ignored path is that the
        collect was REACHED, not that it succeeded. Returns
        (printed, collect_calls)."""
        from dfagent_harness.read_safety import ReadRefused

        collect_calls = {"n": 0}

        def _refused(client, read_fn, restore=True, send_space=True):
            collect_calls["n"] += 1
            raise ReadRefused("test: no game")

        capture_mock = mock.Mock()
        if capture_error is not None:
            capture_mock.side_effect = capture_error
        else:
            capture_mock.return_value = capture
        out = io.StringIO()
        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True, "focus": focus}), \
                mock.patch(
                    "dfagent_harness.dialogs.advance",
                    advance_mock), \
                mock.patch(
                    "dfagent_harness.dialogs.capture_held_textviewer",
                    capture_mock), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    _refused), \
                contextlib.redirect_stdout(out):
            daemon._planner_tick()
        return out.getvalue(), collect_calls["n"]

    def _ok_advance(self, tick):
        def _run(client, **kwargs):
            _run.called = True
            return {"ok": True, "cleared": [], "blocked_by": None,
                    "reason": "clock advancing; no blocking modal",
                    "game_over": False, "tick": tick}
        _run.called = False
        return _run

    def _refusing_advance(self):
        return mock.Mock(side_effect=AssertionError(
            "advance must not run on an ignored report popup"))

    def _captured_rows(self, daemon):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == "dialog_text_captured"]

    def _gate_rows(self, daemon):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == "dialog_gate_decision"]

    # -- VG-51 follow-up: the gate's decision is journaled --------

    def test_gate_decision_row_on_ignore_names_baseline_and_tick(self):
        # A VALID baseline the poller tick moved past is observed
        # advancement: the ignore journals its inputs (baseline +
        # poller tick), alongside the capture row.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._dialog_tick_focus = "textviewer"
            daemon._dialog_tick_value = self._TICK - 1
            daemon._dialog_tick_at = time.monotonic()
            advance = self._refusing_advance()
            self._drive_tick(daemon, "textviewer", advance)
            rows = self._gate_rows(daemon)
            self.assertEqual(len(rows), 1, rows)
            detail = rows[0]["detail"]
            self.assertIn("gate: ignore", detail)
            self.assertIn(f"baseline={self._TICK - 1}", detail)
            self.assertIn(f"poller_tick={self._TICK}", detail)
            self.assertEqual(len(self._captured_rows(daemon)), 1)
            self._close(daemon)

    def test_gate_decision_row_on_stalled_engage_names_ticks(self):
        # Baseline == poller tick: engage, and the row names
        # both ticks so the stall is auditable.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._dialog_tick_focus = "textviewer"
            daemon._dialog_tick_value = self._TICK
            daemon._dialog_tick_at = time.monotonic()
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run)
            self.assertTrue(run.called)
            rows = self._gate_rows(daemon)
            self.assertEqual(len(rows), 1, rows)
            detail = rows[0]["detail"]
            self.assertIn("gate: engage", detail)
            self.assertIn("clock stalled", detail)
            self.assertIn(f"baseline={self._TICK}", detail)
            self.assertIn(f"poller_tick={self._TICK}", detail)
            self._close(daemon)

    def test_gate_decision_row_on_capture_raise_names_the_error(self):
        # Instance 12's gap: a raised capture used to be silent
        # (the daemon swallowed it to None). The engage row now
        # carries the exception.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run,
                             capture_error=RuntimeError("boom"))
            self.assertTrue(run.called)
            rows = self._gate_rows(daemon)
            self.assertEqual(len(rows), 1, rows)
            self.assertIn("gate: engage", rows[0]["detail"])
            self.assertIn("capture raised: boom", rows[0]["detail"])
            self.assertEqual(self._captured_rows(daemon), [])
            self._close(daemon)

    def test_gate_decision_row_on_capture_failed_dict_names_reason(self):
        # The focus probe succeeded but the screen changed before
        # the capture ran: the ok-False capture's reason is the
        # engage reason.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run,
                             capture={
                                 "ok": False,
                                 "reason": ("current screen is not "
                                            "a textviewer: "
                                            "viewscreen_dwarfmodest")})
            self.assertTrue(run.called)
            rows = self._gate_rows(daemon)
            self.assertEqual(len(rows), 1, rows)
            self.assertIn("capture failed", rows[0]["detail"])
            self.assertIn("viewscreen_dwarfmodest", rows[0]["detail"])
            self._close(daemon)

    def test_gate_decision_row_on_game_over_names_title_and_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run,
                             capture=self._GAMEOVER_CAPTURE)
            self.assertTrue(run.called)
            rows = self._gate_rows(daemon)
            self.assertEqual(len(rows), 1, rows)
            detail = rows[0]["detail"]
            self.assertIn("gate: engage", detail)
            self.assertIn("game-over screen", detail)
            self.assertIn("Withered", detail)
            self.assertIn("data/announcement/end3", detail)
            self._close(daemon)

    def test_gate_decision_row_on_stale_tick(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, game_tick=None)
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run)
            self.assertTrue(run.called)
            rows = self._gate_rows(daemon)
            self.assertEqual(len(rows), 1, rows)
            self.assertIn("stale poller tick", rows[0]["detail"])
            self._close(daemon)

    def test_degenerate_capture_engages_and_is_named_unidentified(self):
        # An ok-True capture with no title/page/text identifies
        # nothing (the Lua field reads failed silently): the
        # gate engages instead of ignoring it, and says so.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run,
                             capture={"ok": True, "title": None,
                                      "page_filename": None,
                                      "text": "", "line_count": 0,
                                      "static_page": False})
            self.assertTrue(run.called)
            rows = self._gate_rows(daemon)
            self.assertEqual(len(rows), 1, rows)
            self.assertIn("capture unidentified", rows[0]["detail"])
            self.assertEqual(self._captured_rows(daemon), [])
            self._close(daemon)

    def test_gate_decision_row_deduped_across_identical_ticks(self):
        # One row per decision point, not per tick: two engages
        # with identical inputs journal once.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._dialog_tick_focus = "textviewer"
            daemon._dialog_tick_value = self._TICK
            daemon._dialog_tick_at = time.monotonic()
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run)
            self.assertTrue(run.called)
            run2 = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run2)
            self.assertTrue(run2.called)
            self.assertEqual(len(self._gate_rows(daemon)), 1)
            self._close(daemon)

    def test_gate_decision_rejournals_when_the_decision_changes(self):
        # Observed advancement ignores; a stalled clock then
        # engages, and the changed decision journals a second row.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._dialog_tick_focus = "textviewer"
            daemon._dialog_tick_value = self._TICK - 1
            daemon._dialog_tick_at = time.monotonic()
            advance = self._refusing_advance()
            self._drive_tick(daemon, "textviewer", advance)
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run)
            self.assertTrue(run.called)
            rows = self._gate_rows(daemon)
            self.assertEqual(len(rows), 2, rows)
            # recent_events is newest-first: the engage is rows[0],
            # the ignore rows[1].
            self.assertIn("gate: engage", rows[0]["detail"])
            self.assertIn("clock stalled", rows[0]["detail"])
            self.assertIn("gate: ignore", rows[1]["detail"])
            self._close(daemon)

    def test_gate_decision_rejournals_after_playable_screen(self):
        # A playable screen clears the dedup, so a new popup
        # episode journals its decision fresh — even when the
        # decision text is identical to the last one.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._dialog_tick_focus = "textviewer"
            daemon._dialog_tick_value = self._TICK - 1
            daemon._dialog_tick_at = time.monotonic()
            advance = self._refusing_advance()
            self._drive_tick(daemon, "textviewer", advance)
            self._drive_tick(daemon, "dwarfmode/Default", advance)
            advance.assert_not_called()
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run)
            self.assertTrue(run.called)
            rows = self._gate_rows(daemon)
            self.assertEqual(len(rows), 2, rows)
            self.assertIn("gate: ignore", rows[1]["detail"])
            self.assertIn("gate: engage", rows[0]["detail"])
            self._close(daemon)

    def test_failure_row_carries_entry_paused(self):
        # The VG-51 follow-up failure row: when the advance dies
        # in paused_read, the row carries the entry pause state
        # stamped on the exception chain — False here means the
        # game was running at entry, so a "restore" death was
        # the restore's SetPauseState write (the instance-12
        # shape); True would mean the comparison read died.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            inner = TransportError(
                "connection closed by server while reading "
                "8 bytes (0 received)")
            inner._paused_read_phase = "restore"  # type: ignore[attr-defined]
            inner._paused_read_entry_paused = False  # type: ignore[attr-defined]
            err = AdvanceStepError(
                "is_blocking:tick_after:restore", inner)
            err.__cause__ = inner
            advance = mock.Mock(side_effect=err)
            self._drive_tick(daemon, "textviewer", advance,
                             capture=self._GAMEOVER_CAPTURE)
            events = [e for e in daemon.journal.recent_events()
                      if e["kind"] == "dialog_advance_failed"]
            self.assertEqual(len(events), 1, events)
            detail = events[0]["detail"]
            self.assertIn("is_blocking:tick_after:restore", detail)
            self.assertIn("entry_paused=false", detail)
            self.assertIn("last_known_tick=52399870", detail)
            # The gate row for the game-over engage precedes it.
            rows = self._gate_rows(daemon)
            self.assertEqual(len(rows), 1, rows)
            self.assertIn("game-over screen", rows[0]["detail"])
            self._close(daemon)

    def test_report_textviewer_first_sighting_engages_advance(self):
        # First sighting has no evidence the clock advanced with
        # the screen up: the advance (the existing dialog dismissal
        # path) MUST run. Ignoring it is the S2 stall (2026-12-06):
        # the baseline aged out between multi-minute ticks, so a
        # held textviewer froze the fort indefinitely.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            run = self._ok_advance(self._TICK)
            printed, collects = self._drive_tick(
                daemon, "textviewer", run)
            self.assertTrue(run.called)
            # The engaged tick skips after the dismiss (never act
            # through a screen whose removal is still pending); the
            # capture row still precedes it.
            self.assertEqual(collects, 0, "engaged tick must return")
            self.assertIn("first sighting", printed)
            # The engage path journals its decision (not a
            # dialog_text_captured row — that row belongs to the
            # ignored path; a real dismiss journals its capture in
            # dialog_dismissed). The advance ran with the report up.
            rows = self._gate_rows(daemon)
            self.assertEqual(len(rows), 1, rows)
            self.assertIn("gate: engage", rows[0]["detail"])
            self.assertIn("first sighting", rows[0]["detail"])
            self.assertEqual(daemon._dialog_tick_focus, "textviewer")
            self.assertEqual(daemon._dialog_tick_value, self._TICK)
            self.assertIsNone(daemon._last_ignored_textviewer_focus)
            self._close(daemon)

    def test_report_textviewer_ignored_again_when_clock_advanced(self):
        # A valid baseline and the poller tick moved on: observed
        # advancement, so the popup is still ignored, and the
        # capture is NOT journaled twice for one focus.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._dialog_tick_focus = "textviewer"
            daemon._dialog_tick_value = self._TICK - 10
            daemon._dialog_tick_at = time.monotonic()
            advance = self._refusing_advance()
            self._drive_tick(daemon, "textviewer", advance)
            daemon.poller.last_state = {
                "status": {"year": 129, "year_tick": 387080}}
            printed, collects = self._drive_tick(
                daemon, "textviewer", advance)
            advance.assert_not_called()
            self.assertEqual(collects, 1)
            self.assertEqual(len(self._captured_rows(daemon)), 1)
            self.assertEqual(daemon._dialog_tick_value, self._TICK + 10)
            self._close(daemon)

    def test_report_textviewer_engaged_when_clock_stalled(self):
        # Baseline == poller tick: the clock did not advance with
        # the popup up, so the advance engages as before.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._dialog_tick_focus = "textviewer"
            daemon._dialog_tick_value = self._TICK
            daemon._dialog_tick_at = time.monotonic()
            run = self._ok_advance(self._TICK)
            printed, collects = self._drive_tick(
                daemon, "textviewer", run)
            self.assertTrue(run.called)
            self.assertEqual(collects, 0, "engaged tick must return")
            self.assertEqual(self._captured_rows(daemon), [])
            daemon.planner.tick.assert_not_called()
            self._close(daemon)

    def test_game_over_textviewer_engages_advance(self):
        # A Withered/end3 capture is game-over: the advance runs
        # (the VG-45 dismiss path), never the ignore path.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run,
                             capture=self._GAMEOVER_CAPTURE)
            self.assertTrue(run.called)
            self.assertEqual(self._captured_rows(daemon), [])
            self.assertIsNone(daemon._last_ignored_textviewer_focus)
            self._close(daemon)

    def test_capture_failure_engages_advance(self):
        # A failed capture is unidentified, never ignored.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run,
                             capture_error=RuntimeError("boom"))
            self.assertTrue(run.called)
            self.assertEqual(self._captured_rows(daemon), [])
            self._close(daemon)

    def test_no_game_tick_engages_advance(self):
        # A stale poller tick (None) degrades to the old behaviour:
        # the advance engages, never a stall.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp, game_tick=None)
            run = self._ok_advance(self._TICK)
            self._drive_tick(daemon, "textviewer", run)
            self.assertTrue(run.called)
            self.assertEqual(self._captured_rows(daemon), [])
            self._close(daemon)

    def test_failure_row_carries_tick_and_last_report(self):
        # The VG-51 failure row: when the advance dies, the journal
        # row carries the last known tick and the newest bus report
        # (the textviewer's text when the game-side capture never
        # ran). The newest report wins over an older one.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._remember_event(
                {"type": "report",
                 "data": {"text": "Older report text."}})
            daemon._remember_event(
                {"type": "report",
                 "data": {"text": self._REPORT}})
            daemon._remember_event(
                {"type": "unit_death",
                 "data": {"unit_id": 5073}})
            advance = mock.Mock(side_effect=AdvanceStepError(
                "is_blocking:tick_after:entry",
                TransportError("connection closed by server while "
                               "reading 8 bytes (0 received)")))
            # The game-over capture engages the advance (a report
            # capture would be ignored and never fail); the
            # advance then dies mid-read.
            printed, _ = self._drive_tick(
                daemon, "textviewer", advance,
                capture=self._GAMEOVER_CAPTURE)
            events = [e for e in daemon.journal.recent_events()
                      if e["kind"] == "dialog_advance_failed"]
            self.assertEqual(len(events), 1, events)
            detail = events[0]["detail"]
            self.assertIn("is_blocking:tick_after:entry", detail)
            self.assertIn("last_known_tick=52399870", detail)
            self.assertIn(f"last_bus_report={self._REPORT!r}", detail)
            self.assertNotIn("Older report text.", detail)
            self.assertIn("last_known_tick=52399870", printed)
            daemon.planner.tick.assert_not_called()
            self._close(daemon)

    def test_last_bus_report_text_malformed_degrades(self):
        # Malformed-input table for the bus fallback: non-dicts,
        # wrong types, missing/empty text all read as "no report".
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self.assertIsNone(daemon._last_bus_report_text())
            daemon._remember_event("not a dict")
            daemon._remember_event({"type": "report"})
            daemon._remember_event({"type": "report", "data": "x"})
            daemon._remember_event({"type": "report",
                                    "data": {"text": 123}})
            daemon._remember_event({"type": "report",
                                    "data": {"text": ""}})
            daemon._remember_event({"type": "pause",
                                    "data": {"text": self._REPORT}})
            self.assertIsNone(daemon._last_bus_report_text())
            daemon._remember_event({"type": "report",
                                    "data": {"text": self._REPORT}})
            self.assertEqual(daemon._last_bus_report_text(),
                             self._REPORT)
            self._close(daemon)

    def test_ignored_marker_cleared_on_playable_screen(self):
        # After an ignored popup, a playable screen clears the
        # marker (and the baseline), so the next modal starts fresh.
        # (A valid advancing baseline is needed to reach the ignore
        # path; a first sighting now engages.)
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._dialog_tick_focus = "textviewer"
            daemon._dialog_tick_value = self._TICK - 1
            daemon._dialog_tick_at = time.monotonic()
            advance = self._refusing_advance()
            self._drive_tick(daemon, "textviewer", advance)
            self.assertEqual(daemon._last_ignored_textviewer_focus,
                             "textviewer")
            self._drive_tick(daemon, "dwarfmode/Default", advance)
            advance.assert_not_called()
            self.assertIsNone(daemon._last_ignored_textviewer_focus)
            self.assertIsNone(daemon._dialog_tick_focus)
            self.assertIsNone(daemon._dialog_tick_value)
            self._close(daemon)

class TestAccountingRestartSeed(unittest.TestCase):
    """M7 residuals, daemon side: the restart-baseline seed and
    the fort-change reset across a restart (see
    Daemon._accounting_restart_seed / _on_fort_change). The game
    itself is never touched — the live save dir is set directly
    (the input _vg36c_baseline_at_start would have resolved)."""

    def _daemon(self, tmp, save_dirs=()):
        df_dir = tmp / "df"
        for name in save_dirs:
            (df_dir / "data" / "save" / name).mkdir(parents=True)
            (df_dir / "data" / "save" / name / "world.sav") \
                .write_bytes(b"x")
        daemon = Daemon(config=DaemonConfig(df_dir=str(df_dir)),
                        state_dir=tmp / "state")
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _events(self, daemon, kind):
        return [e["detail"] for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def _seed_store(self, daemon):
        daemon.store.job_ages(1000, [7, 8])
        daemon.store.record_job_queued("FellTree", 2)
        daemon.store.record_job_outcome("FellTree", "completed")

    def _write_journal(self, state_dir):
        import dfagent_harness.daemon as daemon_mod  # noqa: F401
        from dfagent_harness.events import make_event
        lines = [
            make_event("job_completed", "info",
                       {"job_id": 9, "job_type": "Drink2"},
                       source="eventful"),
            make_event("report", "notice", data={"text": "hi"}),
            "this line is not json",
        ]
        (state_dir / "events.jsonl").write_text(
            "".join((json.dumps(line)
                     if not isinstance(line, str) else line) + "\n"
                    for line in lines), encoding="utf-8")

    def _write_offset(self, state_dir, value=0):
        # A saved drain offset: the state dir of an intact
        # same-fort restart, whose first drain is a bounded delta
        # (see _accounting_restart_seed). Tests that expect seeded
        # results must write one — without it the detector is
        # unseeded, whatever the Store/journal hold.
        (state_dir / "drain-offset.json").write_text(
            json.dumps({"offset": value}), encoding="utf-8")

    def test_same_fort_seeds_from_persisted_state(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(
                tmp, ["region2-00125-04-01"])
            self._seed_store(daemon)
            self._write_journal(tmp / "state")
            self._write_offset(tmp / "state")
            daemon_mod._write_fort_identity(
                tmp / "state" / "fort-identity.json",
                "region2-00125-04-01")
            daemon._vg36c_save_dir = "region2-00125-04-01"
            fort, live, done = daemon._accounting_restart_seed()
            self.assertEqual(fort, "region2-00125-04-01")
            self.assertEqual(live, {7, 8})
            self.assertEqual(done, {(9, "Drink2")})
            self.assertEqual(
                self._events(daemon, "fort_changed_reset"), [])
            self.assertEqual(
                len(self._events(daemon, "accounting_seeded")), 1)
            self._close(daemon)

    def test_fort_changed_across_restart_wipes_store(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(
                tmp, ["region2-00125-04-01",
                      "gen2-region7-00332-01-15"])
            self._seed_store(daemon)
            self._write_journal(tmp / "state")
            daemon_mod._write_fort_identity(
                tmp / "state" / "fort-identity.json",
                "region2-00125-04-01")
            daemon._vg36c_save_dir = "gen2-region7-00332-01-15"
            fort, live, done = daemon._accounting_restart_seed()
            self.assertEqual(fort, "gen2-region7-00332-01-15")
            # Unseeded, not empty: the downtime backlog may mix
            # old-fort completions with new-fort ones, so the
            # detector corroborates pre-baseline completions
            # until its first baseline instead of counting them.
            self.assertIsNone(live)
            self.assertIsNone(done)
            self.assertEqual(daemon.store.known_live_job_ids(), set())
            self.assertEqual(
                daemon.store.take_job_accounting([], consume=False),
                {})
            reset = self._events(daemon, "fort_changed_reset")
            self.assertEqual(len(reset), 1, reset)
            self.assertIn("gen2-region7-00332-01-15", reset[0])
            self.assertEqual(
                daemon_mod._read_fort_identity(
                    tmp / "state" / "fort-identity.json"),
                "gen2-region7-00332-01-15")
            self._close(daemon)

    def test_same_fort_backup_reload_does_not_wipe(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(
                tmp, ["region2-00125-04-01"])
            self._seed_store(daemon)
            daemon_mod._write_fort_identity(
                tmp / "state" / "fort-identity.json",
                "region2-00125-04-01")
            # Crash restore: the newest dated backup loads.
            daemon._vg36c_save_dir = "region2-00125-04-01-00125-04-02"
            self._write_offset(tmp / "state")
            fort, live, done = daemon._accounting_restart_seed()
            self.assertEqual(fort, "region2-00125-04-01-00125-04-02")
            self.assertEqual(live, {7, 8})
            self.assertEqual(
                self._events(daemon, "fort_changed_reset"), [])
            self._close(daemon)

    def test_unknown_current_fort_defers_to_poller_check(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp, ["region2-00125-04-01"])
            self._seed_store(daemon)
            daemon_mod._write_fort_identity(
                tmp / "state" / "fort-identity.json",
                "region2-00125-04-01")
            # DF down at start: no live read, seeds stand.
            daemon._vg36c_save_dir = None
            self._write_offset(tmp / "state")
            fort, live, done = daemon._accounting_restart_seed()
            self.assertEqual(fort, "region2-00125-04-01")
            self.assertEqual(live, {7, 8})
            self.assertEqual(
                self._events(daemon, "fort_changed_reset"), [])
            self._close(daemon)

    def test_missing_identity_file_is_migration_not_a_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp, ["region2-00125-04-01"])
            self._seed_store(daemon)
            daemon._vg36c_save_dir = "region2-00125-04-01"
            self._write_offset(tmp / "state")
            fort, live, done = daemon._accounting_restart_seed()
            self.assertEqual(fort, "region2-00125-04-01")
            self.assertEqual(live, {7, 8})
            self.assertEqual(
                self._events(daemon, "fort_changed_reset"), [])
            import dfagent_harness.daemon as daemon_mod
            self.assertEqual(
                daemon_mod._read_fort_identity(
                    tmp / "state" / "fort-identity.json"),
                "region2-00125-04-01")
            self._close(daemon)

    def test_corrupt_identity_file_degrades_to_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp, ["region2-00125-04-01"])
            self._seed_store(daemon)
            (tmp / "state" / "fort-identity.json").write_text(
                "{not json", encoding="utf-8")
            daemon._vg36c_save_dir = "region2-00125-04-01"
            self._write_offset(tmp / "state")
            fort, live, done = daemon._accounting_restart_seed()
            self.assertEqual(fort, "region2-00125-04-01")
            self.assertEqual(live, {7, 8})
            self.assertEqual(
                self._events(daemon, "fort_changed_reset"), [])
            self._close(daemon)

    def test_corrupt_store_seed_degrades_to_empty(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp, ["region2-00125-04-01"])
            daemon._vg36c_save_dir = "region2-00125-04-01"
            self._write_offset(tmp / "state")
            with mock.patch.object(
                    daemon.store, "known_live_job_ids",
                    side_effect=sqlite3.DatabaseError("bad db")):
                fort, live, done = daemon._accounting_restart_seed()
            self.assertEqual(fort, "region2-00125-04-01")
            self.assertEqual(live, set())
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("accounting seed unavailable", errors[0])
            self._close(daemon)

    def test_fresh_state_dir_no_offset_seeds_empty(self):
        # The stale-replay case (2026-12-04 scratch retry) used to
        # make a fresh state dir unseeded: no drain offset meant
        # the first drain replayed the whole watcher log, and the
        # log lives in the DF dir, shared across forts, its rows
        # carrying no fort identity — empty seeds would have
        # counted that replay as genuinely new. Since the
        # events-journal-parked-poller fix a fresh state dir does
        # NOT replay (drain_start_offset starts the drain at the
        # log's end), so there is nothing unattributable to
        # corroborate: the detector seeds with the empty sets, and
        # a completion in neither seed is genuinely new (it can
        # only have been appended after this daemon started).
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp, ["region2-00125-04-01"])
            daemon._vg36c_save_dir = "region2-00125-04-01"
            fort, live, done = daemon._accounting_restart_seed()
            self.assertEqual(fort, "region2-00125-04-01")
            self.assertEqual(live, set())
            self.assertEqual(done, set())
            self.assertEqual(
                self._events(daemon, "accounting_unseeded"), [])
            seeded = self._events(daemon, "accounting_seeded")
            self.assertEqual(len(seeded), 1, seeded)
            self._close(daemon)

    def test_no_offset_unseeded_even_with_journal_pairs(self):
        # A non-empty journal does not rescue a full replay: it
        # covers only the pairs a previous run published, and a
        # replayed completion it never saw is unattributable —
        # this fort's downtime work or another fort's history.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp, ["region2-00125-04-01"])
            self._seed_store(daemon)
            self._write_journal(tmp / "state")
            daemon._vg36c_save_dir = "region2-00125-04-01"
            fort, live, done = daemon._accounting_restart_seed()
            self.assertEqual(fort, "region2-00125-04-01")
            self.assertIsNone(live)
            self.assertIsNone(done)
            self.assertEqual(
                len(self._events(daemon, "accounting_unseeded")),
                1)
            self._close(daemon)

    def test_corrupt_offset_file_is_unseeded(self):
        # A corrupt offset file replays from 0 exactly like a
        # missing one, so it unseeds exactly like a missing one.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp, ["region2-00125-04-01"])
            self._seed_store(daemon)
            self._write_journal(tmp / "state")
            (tmp / "state" / "drain-offset.json").write_text(
                "{not json", encoding="utf-8")
            daemon._vg36c_save_dir = "region2-00125-04-01"
            fort, live, done = daemon._accounting_restart_seed()
            self.assertEqual(fort, "region2-00125-04-01")
            self.assertIsNone(live)
            self.assertIsNone(done)
            self.assertEqual(
                len(self._events(daemon, "accounting_unseeded")),
                1)
            self._close(daemon)

    def test_zero_offset_is_a_saved_offset(self):
        # A saved offset of 0 is a resume, not a full replay: a
        # previous drain saw an empty log, so the replay is
        # bounded to what was appended since — empty seeds are
        # valid here, and the detector is seeded.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp, ["region2-00125-04-01"])
            self._write_offset(tmp / "state", 0)
            daemon._vg36c_save_dir = "region2-00125-04-01"
            fort, live, done = daemon._accounting_restart_seed()
            self.assertEqual(fort, "region2-00125-04-01")
            self.assertEqual(live, set())
            self.assertEqual(done, set())
            self.assertEqual(
                self._events(daemon, "accounting_unseeded"), [])
            self.assertEqual(
                len(self._events(daemon, "accounting_seeded")), 1)
            self._close(daemon)

    def test_on_fort_change_wipes_journals_and_records(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp, ["gen2-region7-00332-01-15"])
            self._seed_store(daemon)
            daemon._on_fort_change("region2-00125-04-01",
                                   "gen2-region7-00332-01-15")
            self.assertEqual(daemon.store.known_live_job_ids(), set())
            self.assertEqual(
                daemon.store.take_job_accounting([], consume=False),
                {})
            reset = self._events(daemon, "fort_changed_reset")
            self.assertEqual(len(reset), 1, reset)
            self.assertEqual(
                daemon_mod._read_fort_identity(
                    tmp / "state" / "fort-identity.json"),
                "gen2-region7-00332-01-15")
            self._close(daemon)

    def test_on_fort_change_store_failure_still_records(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            daemon = self._daemon(tmp, ["gen2-region7-00332-01-15"])
            with mock.patch.object(
                    daemon.store, "reset_job_accounting",
                    side_effect=RuntimeError("db gone")):
                # Never raises: the poller calls this mid-poll.
                daemon._on_fort_change("region2-00125-04-01",
                                       "gen2-region7-00332-01-15")
            errors = self._events(daemon, "daemon_error")
            self.assertEqual(len(errors), 1, errors)
            self.assertEqual(
                len(self._events(daemon, "fort_changed_reset")), 1)
            self.assertEqual(
                daemon_mod._read_fort_identity(
                    tmp / "state" / "fort-identity.json"),
                "gen2-region7-00332-01-15")
            self._close(daemon)

    def test_identity_file_helpers(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            path = tmp / "fort-identity.json"
            self.assertIsNone(daemon_mod._read_fort_identity(path))
            daemon_mod._write_fort_identity(path, "region2")
            self.assertEqual(
                daemon_mod._read_fort_identity(path), "region2")
            path.write_text("{not json", encoding="utf-8")
            self.assertIsNone(daemon_mod._read_fort_identity(path))
            path.write_text(json.dumps({"fort": ""}),
                            encoding="utf-8")
            self.assertIsNone(daemon_mod._read_fort_identity(path))
            path.write_text(json.dumps({"fort": 7}), encoding="utf-8")
            self.assertIsNone(daemon_mod._read_fort_identity(path))
            path.write_text(json.dumps(["region2"]),
                            encoding="utf-8")
            self.assertIsNone(daemon_mod._read_fort_identity(path))


class TestTickWatch(unittest.TestCase):
    """H10: the tick-watch / hang detector (alert only).

    The detector notes the game tick of each completed planner
    collect and fires one ``tick_stagnant`` journal event when the
    tick has not advanced for > 10 min while the gates hold
    (game unpaused, loop resumed, no save in flight). Times here
    are injected monotonic values, so no test waits 10 minutes.
    """

    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def _stagnant(self, daemon):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == "tick_stagnant"]

    def _note_running(self, daemon, tick=100, at=1000.0):
        # A tick noted while the game is running: the pause read
        # below reports unpaused (client None -> the stored value
        # is used, so set it as a successful read would have).
        daemon._tw_last_paused = False
        daemon._tw_last_paused_at = at
        daemon._tick_watch_note_tick(tick, now=at)

    def test_no_tick_seen_never_fires(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._tick_watch_check(now=10000.0)
            self.assertEqual(self._stagnant(daemon), [])
            status = daemon.tick_watch_status()
            self.assertFalse(status["tick_stagnant"])
            self.assertIsNone(status["stagnant_seconds"])
            self.assertIsNone(status["last_tick"])

    def test_advancing_tick_never_fires(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_note_tick(200, now=1500.0)
            daemon._tick_watch_check(now=1500.0 + 599.0)
            self.assertEqual(self._stagnant(daemon), [])

    def test_stagnant_9min_no_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 540.0)
            self.assertEqual(self._stagnant(daemon), [])

    def test_stagnant_11min_fires_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 660.0)
            rows = self._stagnant(daemon)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["tick"], 100)
            self.assertIn("100", rows[0]["detail"])
            self.assertIn("660", rows[0]["detail"])
            self.assertIn("alert only", rows[0]["detail"])
            # A second check with no tick completing fires nothing.
            daemon._tick_watch_check(now=1000.0 + 700.0)
            daemon._tick_watch_check(now=1000.0 + 3600.0)
            self.assertEqual(len(self._stagnant(daemon)), 1)

    def test_paused_game_no_event_and_clock_restarts(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tw_last_paused = True
            daemon._tick_watch_check(now=1000.0 + 660.0)
            self.assertEqual(self._stagnant(daemon), [])
            # The paused check refreshed the clock, so 9 more
            # unpaused minutes still do not fire; 10 do.
            daemon._tw_last_paused = False
            daemon._tick_watch_check(now=1000.0 + 660.0 + 540.0)
            self.assertEqual(self._stagnant(daemon), [])
            daemon._tick_watch_check(now=1000.0 + 660.0 + 601.0)
            self.assertEqual(len(self._stagnant(daemon)), 1)

    def test_loop_paused_no_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.set_loop_paused(True)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 3600.0)
            self.assertEqual(self._stagnant(daemon), [])

    def test_save_in_flight_no_event_and_clock_restarts(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tw_save_in_flight = True
            daemon._tick_watch_check(now=1000.0 + 3600.0)
            self.assertEqual(self._stagnant(daemon), [])
            daemon._tw_save_in_flight = False
            daemon._tick_watch_check(now=1000.0 + 3600.0 + 540.0)
            self.assertEqual(self._stagnant(daemon), [])
            daemon._tick_watch_check(now=1000.0 + 3600.0 + 601.0)
            self.assertEqual(len(self._stagnant(daemon)), 1)

    def test_rearm_after_tick_completes(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 660.0)
            self.assertEqual(len(self._stagnant(daemon)), 1)
            daemon._tick_watch_note_tick(101, now=1700.0)
            daemon._tick_watch_check(now=1700.0 + 660.0)
            rows = self._stagnant(daemon)
            self.assertEqual(len(rows), 2)
            # recent_events is newest-first: the second episode
            # names the new tick.
            self.assertEqual(rows[0]["tick"], 101)

    def test_unknown_pause_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            # No pause read has ever succeeded and there is no
            # client to read one from: never fire on a guess.
            self.assertIsNone(daemon._tw_last_paused)
            daemon._tick_watch_note_tick(100, now=1000.0)
            daemon._tick_watch_check(now=1000.0 + 3600.0)
            self.assertEqual(self._stagnant(daemon), [])

    def test_fresh_pause_read_and_rpc_failure_fallback(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = object()
            daemon._tick_watch_note_tick(100, now=1000.0)
            with mock.patch.object(daemon_mod, "get_paused",
                                   return_value=False):
                daemon._tick_watch_check(now=1000.0 + 660.0)
            self.assertFalse(daemon._tw_last_paused)
            self.assertEqual(len(self._stagnant(daemon)), 1)
            # A failed pause read falls back to the cached value
            # (unpaused) instead of failing closed mid-episode:
            # the second episode still fires after re-arming.
            daemon._tick_watch_note_tick(101, now=2000.0)
            with mock.patch.object(daemon_mod, "get_paused",
                                   side_effect=RuntimeError("RPC down")):
                daemon._tick_watch_check(now=2000.0 + 660.0)
            self.assertEqual(len(self._stagnant(daemon)), 2)

    def test_note_ignores_malformed_tick(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            for bad in (None, "100", True, 1.5):
                daemon._tick_watch_note_tick(bad, now=1000.0)
            self.assertIsNone(daemon._tw_last_tick)
            daemon._tick_watch_note_tick(100, now=1000.0)
            self.assertEqual(daemon._tw_last_tick, 100)

    def test_status_reflects_live_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._tw_last_paused = False
            daemon._tick_watch_note_tick(100)
            status = daemon.tick_watch_status()
            self.assertFalse(status["tick_stagnant"])
            self.assertEqual(status["last_tick"], 100)
            self.assertIsNotNone(status["stagnant_seconds"])
            # Stale by 11 unpaused minutes: stagnant right now.
            daemon._tw_last_advance_at = time.monotonic() - 660.0
            status = daemon.tick_watch_status()
            self.assertTrue(status["tick_stagnant"])
            self.assertGreaterEqual(status["stagnant_seconds"], 660)
            # A paused loop clears the live state (the event, if
            # already fired, is history — the field is "now").
            daemon._loop_paused = True
            self.assertFalse(daemon.tick_watch_status()["tick_stagnant"])

    def test_status_carries_save_dir(self):
        # Year-run-save-strategy: the driver's mid-run quicksave
        # verification reads the loaded save-dir name from the
        # daemon's own status, so it never has to guess it
        # (VG-36e). None until the daemon has read one live.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self.assertIsNone(daemon.status()["save_dir"])
            daemon._vg36c_save_dir = "region2-00125-04-01"
            self.assertEqual(daemon.status()["save_dir"],
                             "region2-00125-04-01")

    def test_health_carries_tick_watch_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._tw_last_paused = False
            daemon._tw_last_tick = 100
            daemon._tw_last_advance_at = time.monotonic() - 660.0
            server, port = _serve(EventBus(), client=_FakeClient(),
                                  daemon=daemon, token=None)
            try:
                status, body = _get(port, "/v1/health")
                self.assertEqual(status, 200)
                self.assertTrue(body["tick_stagnant"])
                self.assertGreaterEqual(body["tick_stagnant_seconds"],
                                        660)
                self.assertEqual(body["tick_stagnant_last_tick"], 100)
            finally:
                server.shutdown()
                server.server_close()

    def test_health_without_detector_defaults_false(self):
        # A daemon object without tick_watch_status (older fakes)
        # reads as "not stagnant", never as an error.
        server, port = _serve(EventBus(), client=_FakeClient(),
                              daemon=object(), token=None)
        try:
            status, body = _get(port, "/v1/health")
            self.assertEqual(status, 200)
            self.assertFalse(body["tick_stagnant"])
            self.assertIsNone(body["tick_stagnant_seconds"])
            self.assertIsNone(body["tick_stagnant_last_tick"])
        finally:
            server.shutdown()
            server.server_close()

    def test_event_names_pause_evidence(self):
        # The event says honestly how "unpaused" was known: a live
        # read names it; a dead RPC falls back to the cached value
        # and the event says so (with the read's age).
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 660.0)
            detail = self._stagnant(daemon)[0]["detail"]
            self.assertIn("unreadable", detail)
            self.assertIn("read 660s ago", detail)
            daemon._tick_watch_note_tick(101, now=2000.0)
            daemon.client = object()
            with mock.patch.object(daemon_mod, "get_paused",
                                   return_value=False):
                daemon._tick_watch_check(now=2000.0 + 660.0)
            detail = self._stagnant(daemon)[0]["detail"]
            self.assertIn("read live", detail)

    def test_watch_thread_fires_without_planner_loop(self):
        # Live 2026-12-03: a planner tick wedged mid-body starved
        # the loop-only check. The watch thread fires on its own
        # cadence whatever the planner thread is doing.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._tw_last_paused = False
            daemon._tw_last_paused_at = time.monotonic()
            # Note the tick 700 s in the past (real clock), so the
            # thread's first check is already past the threshold.
            daemon._tick_watch_note_tick(
                100, now=time.monotonic() - 700.0)
            thread = threading.Thread(
                target=lambda: daemon._tick_watch_loop(interval=0.05),
                daemon=True)
            thread.start()
            try:
                threading.Event().wait(0.3)
            finally:
                daemon._stop.set()
                thread.join(timeout=2.0)
            # No tick completed for far longer than the threshold
            # in wall time (the note is timestamped in the past
            # relative to the real monotonic clock), so the thread
            # must have fired exactly once.
            self.assertEqual(len(self._stagnant(daemon)), 1)

    def test_planner_tick_notes_its_collect_tick(self):
        # Wiring: a completed _planner_tick records the game tick
        # of its full collect, so the watch has a baseline. Year
        # 125 / year_tick 100000 is the clean-base clock shape.
        import dfagent_harness.daemon as daemon_mod
        from dfagent_harness.clock import absolute_tick
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = object()
            state = {"status": {"year": 125, "year_tick": 100000},
                     "jobs": {"list": []}}

            class _FakePlanner:
                ticks = 3

                def tick(self, *args, **kwargs):
                    return [{"ok": True}]

            daemon.planner = _FakePlanner()
            daemon.poller = mock.Mock()
            daemon._compute_trading = lambda state: {}
            daemon._record_snapshot = lambda state: None
            daemon._manager_present = lambda: True
            daemon._derive_sites = lambda state: []
            daemon._derive_dig_site = lambda state: None
            daemon._derive_gather_box = lambda state: None
            daemon._diagnose_suspended_jobs = \
                lambda state, recent_events=None: None
            daemon._sweep_traps = lambda state: None
            daemon._check_goals = lambda state: None
            daemon._quicksave_if_due = lambda: None

            def fake_paused_read(client, fn, restore=False):
                return state

            with mock.patch(
                    "dfagent_harness.ui.get_focus",
                    return_value={"ok": True,
                                  "focus": "dwarfmode/Default"}), \
                    mock.patch("dfagent_harness.ui.fort_loaded",
                               return_value=True), \
                    mock.patch(
                        "dfagent_harness.read_safety.paused_read",
                        side_effect=fake_paused_read), \
                    mock.patch.object(daemon_mod, "get_paused",
                                      return_value=False):
                daemon._planner_tick()
            self.assertEqual(daemon._tw_last_tick,
                             absolute_tick(125, 100000))
            self.assertFalse(daemon._tw_fired)

    def test_save_flag_set_during_quicksave_window(self):
        import dfagent_harness.daemon as daemon_mod
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            df_dir = tmp / "df"
            (df_dir / "data" / "save" / "region2").mkdir(parents=True)
            (df_dir / "data" / "save" / "region2" / "world.sav") \
                .write_bytes(b"x")
            daemon = Daemon(config=DaemonConfig(
                df_dir=str(df_dir),
                # /tmp is a 512 MB tmpfs, below the 10 GiB disk-guard
                # default — the guard would skip this quicksave
                # before the unpause window (same as the H9
                # quicksave fixtures); this test is about the
                # save-in-flight flag, not the guard.
                min_free_disk_bytes=0),
                            state_dir=tmp / "state")
            daemon.client = _SaveClient()
            entered = threading.Event()
            release = threading.Event()
            calls = []

            def fake_set_paused(client, paused):
                calls.append(paused)
                if paused is False:
                    entered.set()
                    release.wait(timeout=10)

            with mock.patch.object(daemon_mod, "set_paused",
                                   fake_set_paused):
                t = threading.Thread(
                    target=lambda: daemon._quicksave_if_due(force=True),
                    daemon=True)
                t.start()
                try:
                    self.assertTrue(entered.wait(timeout=10),
                                    "unpause never started")
                    self.assertTrue(daemon._tw_save_in_flight)
                    (df_dir / "data" / "save"
                     / "region2-00125-04-13").mkdir()
                    release.set()
                    t.join(timeout=15)
                    self.assertFalse(t.is_alive())
                finally:
                    release.set()
            self.assertFalse(daemon._tw_save_in_flight)
            self.assertEqual(calls, [False, True])


class TestFrozenTickGuard(unittest.TestCase):
    """Frozen-tick guard (run-review 2026-12-06 item 5): when the
    game tick has not advanced for > 10 min the alert fires AND
    the guard engages — the planner tick then skips its decide+act
    step until a tick completes on a different game tick (the
    thaw). Times here are injected monotonic values, so no test
    waits 10 minutes."""

    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _events(self, daemon, kind):
        return [e for e in daemon.journal.recent_events()
                if e["kind"] == kind]

    def _guard(self, daemon):
        return self._events(daemon, "tick_stagnant_guard")

    def _resumed(self, daemon):
        return self._events(daemon, "tick_stagnant_guard_resumed")

    def _note_running(self, daemon, tick=100, at=1000.0):
        # A tick noted while the game is running: the pause read
        # below reports unpaused (client None -> the stored value
        # is used, so set it as a successful read would have).
        daemon._tw_last_paused = False
        daemon._tw_last_paused_at = at
        daemon._tick_watch_note_tick(tick, now=at)

    def _state(self, tick=100000, jobs=None, buildings=None):
        # The year half matters: _planner_tick's collect tick is
        # the ABSOLUTE tick (year * 403200 + year_tick), and a
        # status without a year reads as no clock at all — the
        # tick-end note would see None and the guard could never
        # disengage. Year 1, so absolute == 403200 + year_tick.
        state = {
            "status": {"year": 1, "year_tick": tick},
            "jobs": {"list": jobs if jobs is not None else [
                {"id": 1, "type": "ConstructBuilding",
                 "suspend": True, "pos": [95, 106, 175]}]},
        }
        if buildings is not None:
            state["buildings"] = {"list": buildings}
        return state

    def _drive_tick(self, daemon, state, probe_result):
        """One full _planner_tick on dwarfmode/Default with the
        planner stubbed to capture its kwargs (mirrors
        SuspendedConstructionReachableTests._drive_tick). Returns
        the captured planner.tick kwargs — empty when the
        frozen-tick guard skipped the decide step."""
        import dfagent_harness.daemon as daemon_mod

        captured = {}

        class _FakePlanner:
            ticks = 3

            def tick(self, *args, **kwargs):
                captured.update(kwargs)
                return [{"ok": True}]

        daemon.planner = _FakePlanner()
        daemon.poller = mock.Mock()
        daemon._compute_trading = lambda state: {}
        daemon._record_snapshot = lambda state: None
        daemon._manager_present = lambda: True
        daemon._derive_sites = lambda state: []
        daemon._derive_dig_site = lambda state: None
        daemon._derive_gather_box = lambda state: None
        daemon._diagnose_suspended_jobs = \
            lambda state, recent_events=None: None
        daemon._sweep_traps = lambda state: None
        daemon._check_goals = lambda state: None
        daemon._quicksave_if_due = lambda: None

        def fake_paused_read(client, fn, restore=False):
            return state

        with mock.patch(
                "dfagent_harness.ui.get_focus",
                return_value={"ok": True,
                              "focus": "dwarfmode/Default"}), \
                mock.patch("dfagent_harness.ui.fort_loaded",
                           return_value=True), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=fake_paused_read), \
                mock.patch.object(daemon_mod, "get_paused",
                                  return_value=False), \
                mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value=probe_result):
            daemon._planner_tick()
        return captured

    def test_guard_engages_with_alert_at_threshold(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 660.0)
            rows = self._guard(daemon)
            self.assertEqual(len(rows), 1, rows)
            self.assertEqual(rows[0]["tick"], 100)
            self.assertIn("100", rows[0]["detail"])
            self.assertIn("660", rows[0]["detail"])
            self.assertIn("no decisions will be made", rows[0]["detail"])
            self.assertIn("no HAL decision waiting", rows[0]["detail"])
            # The alert fired alongside, as before.
            self.assertEqual(len(self._events(
                daemon, "tick_stagnant")), 1)
            status = daemon.tick_watch_status()
            self.assertTrue(status["guard_engaged"])
            self.assertEqual(status["guard_frozen_tick"], 100)
            self.assertIsNotNone(status["guard_engaged_seconds"])
            # A second check with no tick completing fires nothing.
            daemon._tick_watch_check(now=1000.0 + 700.0)
            daemon._tick_watch_check(now=1000.0 + 3600.0)
            self.assertEqual(len(self._guard(daemon)), 1)

    def test_guard_does_not_engage_before_threshold(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 540.0)
            self.assertEqual(self._guard(daemon), [])
            self.assertFalse(
                daemon.tick_watch_status()["guard_engaged"])

    def test_guard_does_not_engage_on_advancing_tick(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_note_tick(200, now=1500.0)
            daemon._tick_watch_check(now=1500.0 + 599.0)
            self.assertEqual(self._guard(daemon), [])
            self.assertFalse(
                daemon.tick_watch_status()["guard_engaged"])

    def test_guard_does_not_engage_when_game_paused(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tw_last_paused = True
            daemon._tick_watch_check(now=1000.0 + 3600.0)
            self.assertEqual(self._guard(daemon), [])
            self.assertFalse(
                daemon.tick_watch_status()["guard_engaged"])

    def test_guard_does_not_engage_when_loop_paused(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.set_loop_paused(True)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 3600.0)
            self.assertEqual(self._guard(daemon), [])
            self.assertFalse(
                daemon.tick_watch_status()["guard_engaged"])

    def test_guard_disengages_when_tick_advances_and_rearms(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 660.0)
            self.assertEqual(len(self._guard(daemon)), 1)
            self.assertTrue(
                daemon.tick_watch_status()["guard_engaged"])
            # The thaw: a tick completing on a new tick.
            daemon._tick_watch_note_tick(101, now=1700.0)
            rows = self._resumed(daemon)
            self.assertEqual(len(rows), 1, rows)
            self.assertEqual(rows[0]["tick"], 101)
            self.assertIn("100 -> 101", rows[0]["detail"])
            self.assertIn("deciding resumes", rows[0]["detail"])
            status = daemon.tick_watch_status()
            self.assertFalse(status["guard_engaged"])
            self.assertIsNone(status["guard_frozen_tick"])
            self.assertIsNone(status["guard_engaged_seconds"])
            # Re-arm: a second freeze fires a second episode.
            daemon._tick_watch_check(now=1700.0 + 660.0)
            rows = self._guard(daemon)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["tick"], 101)

    def test_guard_disengages_on_rewind(self):
        # A reload rewinds the tick: the state is fresh, so the
        # guard disengages even though the tick went backwards.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 660.0)
            self.assertTrue(
                daemon.tick_watch_status()["guard_engaged"])
            daemon._tick_watch_note_tick(90, now=1700.0)
            self.assertEqual(len(self._resumed(daemon)), 1)
            self.assertFalse(
                daemon.tick_watch_status()["guard_engaged"])

    def test_disengage_never_raises_when_journal_fails(self):
        # Self-review catch: _tick_watch_note_tick promises
        # "Never raises", but the disengage block journaled
        # unguarded — a locked journal DB would have raised out
        # of the tick end. The guard state is already cleared
        # before the journal call, so a failure loses only the
        # record, never the disengage and never the tick.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 660.0)
            self.assertTrue(
                daemon.tick_watch_status()["guard_engaged"])
            with mock.patch.object(
                    daemon.journal, "log_event",
                    side_effect=RuntimeError("db locked")):
                daemon._tick_watch_note_tick(101, now=1700.0)
            self.assertFalse(
                daemon.tick_watch_status()["guard_engaged"])
            self.assertEqual(self._resumed(daemon), [])
            self._close(daemon)

    def test_guard_drops_waiting_hal_decision_on_engage(self):
        from dfagent_harness.decision_llm import (
            EXTERNAL_DECIDER_INBOX)
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            EXTERNAL_DECIDER_INBOX.submit(
                {"base_snapshot_tick": 100, "base_loop_tick": 5,
                 "actions": [], "reasoning": "test"})
            try:
                self._note_running(daemon, tick=100, at=1000.0)
                daemon._tick_watch_check(now=1000.0 + 660.0)
                self.assertFalse(EXTERNAL_DECIDER_INBOX.waiting())
                detail = self._guard(daemon)[0]["detail"]
                self.assertIn("dropped 1 waiting HAL decision",
                              detail)
            finally:
                EXTERNAL_DECIDER_INBOX.clear()

    def test_guard_drops_decision_posted_during_freeze_on_thaw(self):
        from dfagent_harness.decision_llm import (
            EXTERNAL_DECIDER_INBOX)
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                self._note_running(daemon, tick=100, at=1000.0)
                daemon._tick_watch_check(now=1000.0 + 660.0)
                self.assertTrue(
                    daemon.tick_watch_status()["guard_engaged"])
                # HAL posts while frozen, from the frozen tick.
                EXTERNAL_DECIDER_INBOX.submit(
                    {"base_snapshot_tick": 100, "base_loop_tick": 5,
                     "actions": [], "reasoning": "test"})
                self.assertTrue(EXTERNAL_DECIDER_INBOX.waiting())
                daemon._tick_watch_note_tick(101, now=1700.0)
                self.assertFalse(EXTERNAL_DECIDER_INBOX.waiting())
                detail = self._resumed(daemon)[0]["detail"]
                self.assertIn("dropped 1 waiting HAL decision",
                              detail)
            finally:
                EXTERNAL_DECIDER_INBOX.clear()

    def test_status_carries_guard_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            status = daemon.tick_watch_status()
            self.assertFalse(status["guard_engaged"])
            self.assertIsNone(status["guard_frozen_tick"])
            self.assertIsNone(status["guard_engaged_seconds"])
            self._note_running(daemon, tick=100, at=1000.0)
            daemon._tick_watch_check(now=1000.0 + 660.0)
            status = daemon.tick_watch_status()
            self.assertTrue(status["guard_engaged"])
            self.assertEqual(status["guard_frozen_tick"], 100)

    def test_health_carries_guard_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._tw_last_paused = False
            daemon._tw_last_tick = 100
            daemon._tw_last_advance_at = time.monotonic() - 660.0
            daemon._tw_guard_engaged = True
            daemon._tw_guard_frozen_tick = 100
            daemon._tw_guard_engaged_at = time.monotonic() - 660.0
            server, port = _serve(EventBus(), client=_FakeClient(),
                                  daemon=daemon, token=None)
            try:
                status, body = _get(port, "/v1/health")
                self.assertEqual(status, 200)
                self.assertTrue(body["tick_guard_engaged"])
                self.assertEqual(body["tick_guard_frozen_tick"], 100)
                self.assertGreaterEqual(
                    body["tick_guard_engaged_seconds"], 600)
            finally:
                server.shutdown()
                server.server_close()

    def test_health_without_guard_defaults_disengaged(self):
        # A daemon object without tick_watch_status (older fakes)
        # reads as "guard disengaged", never as an error.
        server, port = _serve(EventBus(), client=_FakeClient(),
                              daemon=object(), token=None)
        try:
            status, body = _get(port, "/v1/health")
            self.assertEqual(status, 200)
            self.assertFalse(body["tick_guard_engaged"])
            self.assertIsNone(body["tick_guard_frozen_tick"])
            self.assertIsNone(body["tick_guard_engaged_seconds"])
        finally:
            server.shutdown()
            server.server_close()

    def test_planner_tick_skipped_while_guard_engaged(self):
        # End to end through _planner_tick: while the guard is
        # engaged on the collect's tick, planner.tick is never
        # called — zero decisions on the frozen tick. The thaw
        # tick itself still skips (the guard disengages at the
        # tick-end note, after the decide step); deciding resumes
        # on the tick after.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = object()
            # Absolute tick of the collect: year 1, year_tick
            # 100000 -> 1 * 403200 + 100000.
            frozen = 403200 + 100000
            daemon._tw_last_tick = frozen
            daemon._tw_guard_engaged = True
            daemon._tw_guard_frozen_tick = frozen
            daemon._tw_guard_engaged_at = 1000.0
            captured = self._drive_tick(
                daemon, self._state(tick=100000),
                {"ok": True, "reachable": True})
            self.assertEqual(captured, {})
            self.assertTrue(daemon._tw_guard_engaged)
            captured = self._drive_tick(
                daemon, self._state(tick=100001),
                {"ok": True, "reachable": True})
            self.assertEqual(captured, {})
            # The thaw tick's end note disengaged the guard.
            self.assertFalse(daemon._tw_guard_engaged)
            self.assertEqual(len(self._resumed(daemon)), 1)
            captured = self._drive_tick(
                daemon, self._state(tick=100002),
                {"ok": True, "reachable": True})
            self.assertNotEqual(captured, {})
            self._close(daemon)

    def test_planner_tick_runs_when_guard_disengaged(self):
        # Control: with the guard disengaged the same drive
        # reaches planner.tick.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = object()
            captured = self._drive_tick(
                daemon, self._state(tick=100000),
                {"ok": True, "reachable": True})
            self.assertNotEqual(captured, {})
            self._close(daemon)


class TestTaskPopupResolverScope(unittest.TestCase):
    """2026-12-06: run_task installs the daemon's existing LP-17
    capture/dismiss resolver for the whole task, so an action wait
    blocked by a fresh announcement popup resolves it instead of
    failing the task on the paused frozen game-tick age. The scope
    is reset on exit (no leak into later calls)."""

    def test_run_task_installs_the_resolver_and_resets_it(self):
        from types import SimpleNamespace
        seen = {}

        def fake_single(name, spec, started, wait, count, kwargs):
            seen["resolver"] = actions._POPUP_RESOLVER.get()
            return {"ok": True, "action": f"task:{name}"}

        resolver = lambda: True  # noqa: E731 - identity only
        fake = SimpleNamespace(
            client=object(), lock=threading.RLock(), _task_depth=0,
            _run_single_task=fake_single,
            _resolve_announcement_popup=resolver)
        out = Daemon.run_task(fake, "brew", wait=1.0)
        self.assertTrue(out.get("ok"))
        self.assertIs(seen.get("resolver"), resolver)
        self.assertIsNone(actions._POPUP_RESOLVER.get())

if __name__ == "__main__":
    unittest.main()

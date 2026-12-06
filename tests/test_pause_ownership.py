"""Offline tests for pause-state ownership (daemon-poller-unpause).

Live 2026-12-06, farm task on scratch: a task's ``_wait_for_paused``
failed as ``_Fail("verification", "pause flag did not stick: wanted
True, got False")`` while a snapshot collect / planner tick was in
flight, and a deterministic two-thread run showed a ``paused_read``
restore unpausing the game under a task that had paused mid-read.
The poller itself never writes the flag (verified in code); the
writers are the tick-end unpause and the restores.

These tests cover the fix with a fake client — no game required —
using the REAL ``set_paused`` / ``paused_read`` /
``_wait_for_paused`` so the ownership registry and the RPC lock are
exercised, not mocked. The live before/after proof is in
``proof/daemon-poller-unpause/`` (run_repro.py, pre/ vs post/).
"""

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.actions import (  # noqa: E402
    _Fail, _foreign_pause_owner_active, _wait_for_paused,
    pause_owner, pause_rpc_lock, set_paused)
from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402
from dfagent_harness.read_safety import paused_read  # noqa: E402


class _FakeClient:
    """A DFHack client fake with a real pause flag.

    ``call`` implements the three RPCs the pause paths use:
    GetPauseState (returns ``(state, None)`` — ``get_paused``
    unpacks a pair and reads ``state.Value``), SetPauseState
    (writes the flag unless ``stuck``) and PassKeyboardEvent (the
    Space recovery; counted, never toggles the flag — the game
    does that, and the fake has no game).

    With ``stuck=True`` SetPauseState is ignored, so a
    ``send_space=False`` write raises ``_Fail`` exactly as a
    post-reload flag that does not stick (VG-42). ``set_calls``
    records every write; ``events`` records the write/verify
    interleaving for the serialisation test.
    """

    def __init__(self, *, paused=False, stuck=False):
        self._paused = paused
        self._stuck = stuck
        self._lock = threading.Lock()
        self.set_calls = []
        self.space_presses = 0
        self.events = []

    def call(self, name, *args, **kwargs):
        if name == "GetPauseState":
            with self._lock:
                self.events.append(("get", threading.current_thread().name))
                return SimpleNamespace(Value=self._paused), None
        if name == "SetPauseState":
            req = args[0]
            with self._lock:
                self.events.append(
                    ("set-start", threading.current_thread().name))
            # Widen the write -> verify window: a second writer
            # landing here is the race the RPC lock closes.
            time.sleep(0.02)
            with self._lock:
                self.set_calls.append(bool(req.Value))
                if not self._stuck:
                    self._paused = bool(req.Value)
                self.events.append(
                    ("set-end", threading.current_thread().name))
            return None
        if name == "PassKeyboardEvent":
            with self._lock:
                self.space_presses += 1
            return None
        raise AssertionError(f"unexpected RPC {name}")

    def paused(self):
        with self._lock:
            return self._paused


def _run_thread(target):
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread


class TestPauseOwnership(unittest.TestCase):
    """The restore rule: skip while a foreign owner is active."""

    def test_paused_read_restore_skipped_under_active_task(self):
        # The deterministic phase-D case: the reader's entry state
        # is RUNNING; the task pauses mid-read and is still inside
        # its scope when the reader's finally runs. The restore
        # must be skipped -- the game stays paused.
        client = _FakeClient(paused=False)
        lock = threading.RLock()
        reader_paused = threading.Event()
        task_paused = threading.Event()

        def read_fn():
            reader_paused.set()
            self.assertTrue(task_paused.wait(timeout=5))
            time.sleep(0.2)
            return "ok"

        def reader():
            with pause_owner("snapshot"), pause_rpc_lock(lock):
                self.assertEqual(paused_read(client, read_fn), "ok")

        def task():
            self.assertTrue(reader_paused.wait(timeout=5))
            with pause_owner("task"), pause_rpc_lock(lock):
                set_paused(client, True, send_space=False)
                task_paused.set()
                time.sleep(1.0)

        reader_thread = _run_thread(reader)
        task_thread = _run_thread(task)
        reader_thread.join(timeout=10)
        task_thread.join(timeout=10)
        self.assertFalse(reader_thread.is_alive())
        self.assertFalse(task_thread.is_alive())
        self.assertTrue(client.paused())

    def test_paused_read_restore_proceeds_without_foreign_owner(self):
        # Same shape, no task at all: the restore runs and the game
        # is running again.
        client = _FakeClient(paused=False)
        self.assertEqual(paused_read(client, lambda: "ok"), "ok")
        self.assertFalse(client.paused())

    def test_paused_read_restore_proceeds_without_any_owner(self):
        # No owner installed anywhere (plain CLI / script shape):
        # the pre-fix behaviour is preserved -- a task that paused
        # mid-read with no owner installed still gets restored over.
        # The fix changes nothing when nobody owns the flag.
        client = _FakeClient(paused=False)
        reader_paused = threading.Event()
        task_paused = threading.Event()

        def read_fn():
            reader_paused.set()
            self.assertTrue(task_paused.wait(timeout=5))
            time.sleep(0.2)
            return "ok"

        def reader():
            self.assertEqual(paused_read(client, read_fn), "ok")

        def task():
            self.assertTrue(reader_paused.wait(timeout=5))
            set_paused(client, True, send_space=False)
            task_paused.set()

        reader_thread = _run_thread(reader)
        task_thread = _run_thread(task)
        reader_thread.join(timeout=10)
        task_thread.join(timeout=10)
        self.assertFalse(reader_thread.is_alive())
        self.assertFalse(task_thread.is_alive())
        self.assertFalse(client.paused())

    def test_same_owner_nested_write_does_not_block_restore(self):
        # An act() inside a paused_read runs in the read's own
        # scope: its token is on this thread's stack, so it is not
        # foreign and the restore proceeds.
        client = _FakeClient(paused=False)

        def read_fn():
            set_paused(client, True, send_space=False)
            return "ok"

        with pause_owner("snapshot"):
            self.assertEqual(paused_read(client, read_fn), "ok")
        self.assertFalse(client.paused())
        self.assertFalse(_foreign_pause_owner_active())

    def test_foreign_owner_seen_from_ownerless_scope(self):
        # A snapshot read with no owner installed sees every
        # task/tick token as foreign and defers its restore.
        holder = threading.Event()
        release = threading.Event()

        def other():
            with pause_owner("task"):
                holder.set()
                self.assertTrue(release.wait(timeout=5))

        thread = _run_thread(other)
        self.assertTrue(holder.wait(timeout=5))
        try:
            self.assertTrue(_foreign_pause_owner_active())
        finally:
            release.set()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertFalse(_foreign_pause_owner_active())

    def test_owner_tokens_are_unique_and_scoped(self):
        # Two concurrent same-kind owners get distinct tokens, and
        # exiting a scope removes its token -- no leak leaves a
        # restore skipped forever.
        with pause_owner("task"):
            with pause_owner("task"):
                self.assertTrue(_foreign_pause_owner_active() is False)
            self.assertFalse(_foreign_pause_owner_active())
        self.assertFalse(_foreign_pause_owner_active())


class TestWaitForPausedRestore(unittest.TestCase):
    """_wait_for_paused's finally obeys the same ownership rule."""

    def test_wait_restore_skipped_under_active_task(self):
        client = _FakeClient(paused=False)
        lock = threading.RLock()
        other_active = threading.Event()
        release = threading.Event()

        def other():
            with pause_owner("task"), pause_rpc_lock(lock):
                other_active.set()
                self.assertTrue(release.wait(timeout=5))

        thread = _run_thread(other)
        self.assertTrue(other_active.wait(timeout=5))
        try:
            with pause_rpc_lock(lock):
                result = _wait_for_paused(
                    client, lambda: other_active.is_set(),
                    timeout=10, burst=0.05)
            self.assertTrue(result)
        finally:
            release.set()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertTrue(client.paused())

    def test_wait_restore_proceeds_without_foreign_owner(self):
        client = _FakeClient(paused=False)
        result = _wait_for_paused(client, lambda: True, timeout=5)
        self.assertTrue(result)
        self.assertFalse(client.paused())


class TestSetPausedSerialisation(unittest.TestCase):
    """Every set_paused write+verify runs under the installed lock."""

    def test_concurrent_writes_do_not_interleave(self):
        client = _FakeClient(paused=False)
        lock = threading.RLock()
        barrier = threading.Barrier(2)

        def writer(want):
            barrier.wait(timeout=5)
            with pause_rpc_lock(lock):
                set_paused(client, want, send_space=False)

        first = _run_thread(lambda: writer(True))
        second = _run_thread(lambda: writer(False))
        first.join(timeout=10)
        second.join(timeout=10)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        # Between a set-start and its set-end no other thread's
        # event may appear: the write+verify was atomic.
        open_write = None
        for kind, thread_name in client.events:
            if kind == "set-start":
                self.assertIsNone(open_write)
                open_write = thread_name
            elif kind == "set-end":
                self.assertEqual(open_write, thread_name)
                open_write = None
            else:  # a verify read
                self.assertIsNone(open_write)
        self.assertIsNone(open_write)

    def test_no_lock_installed_is_a_bare_write(self):
        # With no lock installed set_paused behaves exactly as
        # before (plain CLI / scripts / tests).
        client = _FakeClient(paused=False)
        self.assertTrue(set_paused(client, True, send_space=False))
        self.assertTrue(client.paused())
        self.assertFalse(set_paused(client, False, send_space=False))
        self.assertFalse(client.paused())

    def test_stuck_flag_still_fails_loudly_without_space(self):
        # VG-42, unchanged by the wrapper: a send_space=False
        # caller fails loudly by itself and sends no Space.
        client = _FakeClient(paused=False, stuck=True)
        with self.assertRaises(_Fail):
            set_paused(client, True, send_space=False)
        self.assertEqual(client.space_presses, 0)

    def test_stuck_flag_with_space_sends_one_space_then_fails(self):
        # The default path keeps its proven recovery: one Space,
        # one retry, then the loud _Fail. One Space keypress is two
        # PassKeyboardEvent calls (down + up).
        client = _FakeClient(paused=False, stuck=True)
        with self.assertRaises(_Fail):
            set_paused(client, True, send_space=True)
        self.assertEqual(client.space_presses, 2)


class TestTickEndUnpauseOwnership(unittest.TestCase):
    """_unpause_at_tick_end skips while a task is in flight."""

    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def test_tick_end_unpause_skipped_while_task_in_flight(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = _FakeClient(paused=True)
            daemon._task_depth = 1
            daemon._unpause_at_tick_end()
            self.assertTrue(daemon.client.paused())

    def test_tick_end_unpause_runs_when_no_task_in_flight(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.client = _FakeClient(paused=True)
            daemon._task_depth = 0
            daemon._unpause_at_tick_end()
            self.assertFalse(daemon.client.paused())


if __name__ == "__main__":
    unittest.main()

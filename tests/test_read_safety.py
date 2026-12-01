"""Offline tests for read safety (world-model design §8).

The live behaviour (pause before read, poller skip while running) is
covered by tests/test_read_safety_live.py against a real game. These
tests cover the refusal path and the detector's pause baseline with
fakes, no game required.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import events as ev  # noqa: E402
from dfagent_harness.actions import _Fail  # noqa: E402
from dfagent_harness.dialogs import _paused_read_phase  # noqa: E402
from dfagent_harness.dialogs import paused_read_entry_paused  # noqa: E402
from dfagent_harness.read_safety import (  # noqa: E402
    ReadRefused, paused_read)
from dfhack_rpc.errors import TransportError  # noqa: E402


class TestPausedReadPhaseTag(unittest.TestCase):
    """VG-51: every paused_read failure is stamped with the phase
    that died (entry / pause / read / restore), on the exception
    itself or its __cause__ chain; the happy path stamps nothing."""

    _DEAD = TransportError(
        "connection closed by server while reading 8 bytes")

    def _patch_pause(self, get, set_paused):
        return (mock.patch(
            "dfagent_harness.read_safety.get_paused",
            side_effect=get), mock.patch(
            "dfagent_harness.read_safety.set_paused",
            side_effect=set_paused))

    def test_entry_phase_when_first_get_dies(self):
        get, set_paused = self._patch_pause(
            self._DEAD, lambda *a, **k: True)
        with get, set_paused:
            with self.assertRaises(TransportError) as ctx:
                paused_read(object(), lambda: {"ok": True})
        self.assertEqual(
            getattr(ctx.exception, "_paused_read_phase", None),
            "entry")

    def test_pause_phase_when_set_fails_verification(self):
        # The _Fail is converted to ReadRefused; the phase rides
        # the __cause__ (the _Fail), not the ReadRefused itself.
        get, set_paused = self._patch_pause(
            lambda client: False,
            mock.Mock(side_effect=_Fail("verification", "no stick")))
        with get, set_paused:
            with self.assertRaises(ReadRefused) as ctx:
                paused_read(object(), lambda: {"ok": True})
        self.assertEqual(
            _paused_read_phase(ctx.exception), "pause")

    def test_pause_phase_when_set_dies_raw(self):
        get, set_paused = self._patch_pause(
            lambda client: False,
            mock.Mock(side_effect=self._DEAD))
        with get, set_paused:
            with self.assertRaises(TransportError) as ctx:
                paused_read(object(), lambda: {"ok": True})
        self.assertEqual(
            getattr(ctx.exception, "_paused_read_phase", None),
            "pause")

    def test_read_phase_when_read_fn_dies(self):
        state = {"paused": False}

        def _set_paused(client, paused, send_space=True):
            state["paused"] = paused
            return paused

        get, set_paused = self._patch_pause(
            lambda client: state["paused"], _set_paused)
        with get, set_paused:
            with self.assertRaises(TransportError) as ctx:
                paused_read(object(), mock.Mock(side_effect=self._DEAD))
        self.assertEqual(
            getattr(ctx.exception, "_paused_read_phase", None),
            "read")
        # The restore still ran after the failed read.
        self.assertFalse(state["paused"])

    def test_restore_phase_when_restore_get_dies(self):
        state = {"paused": False}
        gets = {"n": 0}

        def _get_paused(client):
            gets["n"] += 1
            if gets["n"] == 2:
                raise self._DEAD
            return state["paused"]

        def _set_paused(client, paused, send_space=True):
            state["paused"] = paused
            return paused

        get, set_paused = self._patch_pause(_get_paused, _set_paused)
        with get, set_paused:
            with self.assertRaises(TransportError) as ctx:
                paused_read(object(), lambda: {"ok": True})
        self.assertEqual(
            getattr(ctx.exception, "_paused_read_phase", None),
            "restore")

    def test_restore_phase_when_restore_set_dies(self):
        state = {"paused": False}
        sets = {"n": 0}

        def _set_paused(client, paused, send_space=True):
            sets["n"] += 1
            if sets["n"] == 2:
                raise self._DEAD
            state["paused"] = paused
            return paused

        get, set_paused = self._patch_pause(
            lambda client: state["paused"], _set_paused)
        with get, set_paused:
            with self.assertRaises(TransportError) as ctx:
                paused_read(object(), lambda: {"ok": True})
        self.assertEqual(
            getattr(ctx.exception, "_paused_read_phase", None),
            "restore")

    def test_phase_lookup_walks_causes_and_rejects_non_string(self):
        plain = RuntimeError("boom")
        self.assertIsNone(_paused_read_phase(plain))
        tagged = RuntimeError("boom")
        tagged._paused_read_phase = "read"  # type: ignore[attr-defined]
        self.assertEqual(_paused_read_phase(tagged), "read")
        bad_tag = RuntimeError("boom")
        bad_tag._paused_read_phase = 123  # type: ignore[attr-defined]
        self.assertIsNone(_paused_read_phase(bad_tag))
        wrapped = RuntimeError("outer")
        cause = RuntimeError("inner")
        cause._paused_read_phase = "pause"  # type: ignore[attr-defined]
        wrapped.__cause__ = cause
        self.assertEqual(_paused_read_phase(wrapped), "pause")


class TestPausedReadEntryPausedStamp(unittest.TestCase):
    """VG-51 follow-up: every paused_read failure after the entry
    read is stamped with the entry pause state (True: the game
    was paused when the read started; False: it was running), on
    the exception itself or its __cause__ chain. An entry-phase
    failure carries no stamp — the flag read itself died, so the
    entry state is unknown. The stamp is what decides whether a
    "restore" death was the comparison read (entry paused: the
    restore wrote nothing) or a SetPauseState write (entry
    running: the restore unpaused).

    Fresh TransportError instances per test: the stamp sits ON
    the exception, so a shared instance would carry a stale
    stamp from an earlier test into the next one."""

    def _patch_pause(self, get, set_paused):
        return (mock.patch(
            "dfagent_harness.read_safety.get_paused",
            side_effect=get), mock.patch(
            "dfagent_harness.read_safety.set_paused",
            side_effect=set_paused))

    def test_no_stamp_when_entry_get_dies(self):
        dead = TransportError(
            "connection closed by server while reading 8 bytes")
        get, set_paused = self._patch_pause(
            dead, lambda *a, **k: True)
        with get, set_paused:
            with self.assertRaises(TransportError) as ctx:
                paused_read(object(), lambda: {"ok": True})
        self.assertEqual(
            getattr(ctx.exception, "_paused_read_phase", None),
            "entry")
        self.assertIsNone(paused_read_entry_paused(ctx.exception))

    def test_entry_running_when_pause_set_fails_verification(self):
        # The _Fail is converted to ReadRefused; the stamp rides
        # the __cause__ (the _Fail), not the ReadRefused itself.
        get, set_paused = self._patch_pause(
            lambda client: False,
            mock.Mock(side_effect=_Fail("verification", "no stick")))
        with get, set_paused:
            with self.assertRaises(ReadRefused) as ctx:
                paused_read(object(), lambda: {"ok": True})
        self.assertEqual(
            _paused_read_phase(ctx.exception), "pause")
        self.assertIs(paused_read_entry_paused(ctx.exception), False)

    def test_entry_running_when_pause_set_dies_raw(self):
        dead = TransportError(
            "connection closed by server while reading 8 bytes")
        get, set_paused = self._patch_pause(
            lambda client: False,
            mock.Mock(side_effect=dead))
        with get, set_paused:
            with self.assertRaises(TransportError) as ctx:
                paused_read(object(), lambda: {"ok": True})
        self.assertIs(paused_read_entry_paused(ctx.exception), False)

    def test_entry_running_when_read_fn_dies(self):
        state = {"paused": False}

        def _set_paused(client, paused, send_space=True):
            state["paused"] = paused
            return paused

        dead = TransportError(
            "connection closed by server while reading 8 bytes")
        get, set_paused = self._patch_pause(
            lambda client: state["paused"], _set_paused)
        with get, set_paused:
            with self.assertRaises(TransportError) as ctx:
                paused_read(object(), mock.Mock(side_effect=dead))
        self.assertIs(paused_read_entry_paused(ctx.exception), False)
        self.assertFalse(state["paused"])

    def test_entry_paused_when_read_fn_dies(self):
        # Game already paused at entry: no set_paused call runs,
        # the read dies, the restore writes nothing — the stamp
        # is True, so a later restore death on this shape would
        # be the comparison read, not a write.
        dead = TransportError(
            "connection closed by server while reading 8 bytes")
        get, set_paused = self._patch_pause(
            lambda client: True,
            mock.Mock(side_effect=AssertionError("must not pause")))
        with get, set_paused:
            with self.assertRaises(TransportError) as ctx:
                paused_read(object(), mock.Mock(side_effect=dead))
        self.assertIs(paused_read_entry_paused(ctx.exception), True)

    def test_entry_running_when_restore_get_dies(self):
        state = {"paused": False}
        gets = {"n": 0}

        def _get_paused(client):
            gets["n"] += 1
            if gets["n"] == 2:
                raise TransportError(
                    "connection closed by server while reading "
                    "8 bytes")
            return state["paused"]

        def _set_paused(client, paused, send_space=True):
            state["paused"] = paused
            return paused

        get, set_paused = self._patch_pause(_get_paused, _set_paused)
        with get, set_paused:
            with self.assertRaises(TransportError) as ctx:
                paused_read(object(), lambda: {"ok": True})
        self.assertEqual(
            _paused_read_phase(ctx.exception), "restore")
        self.assertIs(paused_read_entry_paused(ctx.exception), False)

    def test_entry_running_when_restore_set_dies(self):
        state = {"paused": False}
        sets = {"n": 0}

        def _set_paused(client, paused, send_space=True):
            sets["n"] += 1
            if sets["n"] == 2:
                raise TransportError(
                    "connection closed by server while reading "
                    "8 bytes")
            state["paused"] = paused
            return paused

        get, set_paused = self._patch_pause(
            lambda client: state["paused"], _set_paused)
        with get, set_paused:
            with self.assertRaises(TransportError) as ctx:
                paused_read(object(), lambda: {"ok": True})
        self.assertEqual(
            _paused_read_phase(ctx.exception), "restore")
        self.assertIs(paused_read_entry_paused(ctx.exception), False)

    def test_entry_lookup_walks_causes_and_rejects_non_bool(self):
        plain = RuntimeError("boom")
        self.assertIsNone(paused_read_entry_paused(plain))
        tagged = RuntimeError("boom")
        tagged._paused_read_entry_paused = True  # type: ignore[attr-defined]
        self.assertIs(paused_read_entry_paused(tagged), True)
        bad_tag = RuntimeError("boom")
        bad_tag._paused_read_entry_paused = 1  # type: ignore[attr-defined]
        self.assertIsNone(paused_read_entry_paused(bad_tag))
        bad_tag2 = RuntimeError("boom")
        bad_tag2._paused_read_entry_paused = "yes"  # type: ignore[attr-defined]
        self.assertIsNone(paused_read_entry_paused(bad_tag2))
        wrapped = RuntimeError("outer")
        cause = RuntimeError("inner")
        cause._paused_read_entry_paused = False  # type: ignore[attr-defined]
        wrapped.__cause__ = cause
        self.assertIs(paused_read_entry_paused(wrapped), False)


class TestPausedReadRefusal(unittest.TestCase):
    def test_refuses_when_pause_cannot_be_verified(self):
        # Game running, set_paused raises (flag will not stick):
        # the read is refused and the read function never runs.
        calls = []

        def _read():
            calls.append(True)
            return {"ok": True}

        with mock.patch(
                "dfagent_harness.read_safety.get_paused",
                return_value=False), mock.patch(
                "dfagent_harness.read_safety.set_paused",
                side_effect=_Fail("verification", "flag did not stick")):
            with self.assertRaises(ReadRefused):
                paused_read(object(), _read)
        self.assertEqual(calls, [], "read_fn ran despite refusal")

    def test_pauses_before_read_and_restores(self):
        # Game running on entry: the gate pauses, reads while paused,
        # and restores running afterwards.
        state = {"paused": False}
        seen = {}

        def _get_paused(client):
            return state["paused"]

        def _set_paused(client, paused, send_space=True):
            state["paused"] = paused
            return paused

        def _read():
            seen["paused_during_read"] = state["paused"]
            return {"status": {"paused": True}}

        with mock.patch(
                "dfagent_harness.read_safety.get_paused",
                side_effect=_get_paused), mock.patch(
                "dfagent_harness.read_safety.set_paused",
                side_effect=_set_paused):
            out = paused_read(object(), _read)
        self.assertEqual(out, {"status": {"paused": True}})
        self.assertTrue(seen["paused_during_read"],
                        "read_fn ran while the game was running")
        self.assertFalse(state["paused"],
                         "entry pause state (running) was not restored")

    def test_from_paused_stays_paused(self):
        state = {"paused": True}
        seen = {}

        def _get_paused(client):
            return state["paused"]

        def _set_paused(client, paused, send_space=True):
            state["paused"] = paused
            return paused

        def _read():
            seen["paused_during_read"] = state["paused"]
            return {"status": {"paused": True}}

        with mock.patch(
                "dfagent_harness.read_safety.get_paused",
                side_effect=_get_paused), mock.patch(
                "dfagent_harness.read_safety.set_paused",
                side_effect=_set_paused):
            paused_read(object(), _read)
        self.assertTrue(seen["paused_during_read"])
        self.assertTrue(state["paused"],
                        "gate unpaused a game that was paused on entry")


class TestPausedReadSendSpace(unittest.TestCase):
    """VG-42: paused_read threads send_space through to both
    set_paused calls (the pause and the restore)."""

    def _run(self, entry_paused, **kwargs):
        state = {"paused": entry_paused}
        calls = []

        def _get_paused(client):
            return state["paused"]

        def _set_paused(client, paused, send_space=True):
            calls.append((paused, send_space))
            state["paused"] = paused
            return paused

        with mock.patch(
                "dfagent_harness.read_safety.get_paused",
                side_effect=_get_paused), mock.patch(
                "dfagent_harness.read_safety.set_paused",
                side_effect=_set_paused):
            paused_read(object(), lambda: {"ok": True}, **kwargs)
        return state, calls

    def test_send_space_false_reaches_pause_and_restore(self):
        # Game running on entry: the gate pauses (send_space
        # False), reads, and restores running (send_space False).
        state, calls = self._run(False, send_space=False)
        self.assertEqual(calls, [(True, False), (False, False)])
        self.assertFalse(state["paused"],
                         "entry pause state (running) was not restored")

    def test_send_space_defaults_true(self):
        # The default is True: existing callers keep the Space
        # recovery unless they opt out.
        _, calls = self._run(False)
        self.assertEqual(calls, [(True, True), (False, True)])

    def test_send_space_false_from_paused_needs_no_pause_call(self):
        # Game already paused: no set_paused call at all (and no
        # restore — the read leaves the state alone).
        _, calls = self._run(True, send_space=False)
        self.assertEqual(calls, [])


class TestNotePause(unittest.TestCase):
    def _detector_with_baseline(self, paused=True):
        d = ev.DiffDetector()
        baseline = {"status": {"paused": paused, "year_tick": 100,
                               "year": 125},
                    "units": {"citizens": []}, "jobs": {"list": []},
                    "reports": {"announcements": [], "reports": []},
                    "stocks": None, "mandates": []}
        self.assertEqual(d.detect(baseline), [])
        return d

    def test_toggle_reports_event_and_keeps_baseline_true(self):
        d = self._detector_with_baseline(paused=True)
        event = d.note_pause(False)
        self.assertIsNotNone(event, "pause toggle not reported")
        self.assertEqual(event["type"], "pause")
        self.assertEqual(event["data"], {"paused": False})
        # No change on a repeat: no duplicate event.
        self.assertIsNone(d.note_pause(False))
        # The return transition is visible to the next full diff
        # (the baseline was kept true), not swallowed.
        event = d.note_pause(True)
        self.assertIsNotNone(event)
        self.assertEqual(event["data"], {"paused": True})
        # And a full detect() after the toggle does not re-fire it:
        # the baseline now says paused=True, matching the new state.
        state = {"status": {"paused": True, "year_tick": 200,
                            "year": 125},
                 "units": {"citizens": []}, "jobs": {"list": []},
                 "reports": {"announcements": [], "reports": []},
                 "stocks": None, "mandates": []}
        events = d.detect(state)
        self.assertEqual([e for e in events if e["type"] == "pause"], [])

    def test_no_baseline_reports_nothing(self):
        d = ev.DiffDetector()
        self.assertIsNone(d.note_pause(False))


if __name__ == "__main__":
    unittest.main()

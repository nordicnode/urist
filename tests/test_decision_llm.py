"""Tests for the live-loop model decider (LLM live play, step 2).

Offline only: every model call goes through an injected fake
transport — no test here ever touches a real provider. The
malformed-input table for parse_model_reply is carried over from
the driver's tests (the function moved into the package); the
budget / breaker / provider-chain behaviour is pinned with a
fake clock and fake UTC time.
"""

import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402
from dfagent_harness.decision_llm import (  # noqa: E402
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_KNOWLEDGE,
    ModelAttempt,
    ModelCallError,
    ModelDecider,
    compact_catalog_text,
    live_system_prompt,
    parse_model_reply,
)
from dfagent_harness.decisions import _row_view  # noqa: E402
from dfagent_harness.planner import (  # noqa: E402
    Decision,
    Journal,
    Planner,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / \
    "observe-athelunol.json"

SNAPSHOT = "Population: 7 citizens. Drink: 40. Food: 80."


def _reply(*actions):
    return json.dumps({"reasoning": "test", "actions": list(actions)})


def _action(name, **kw):
    out = {"action": name, "kwargs": kw.pop("kwargs", {}),
           "reason": kw.pop("reason", "test")}
    out.update(kw)
    return out


class FakeJournal:
    """Records journal events; log_decision is never called on it
    (the decider only logs events)."""

    def __init__(self):
        self.events = []

    def log_event(self, kind, detail="", tick=None):
        self.events.append({"kind": kind, "detail": detail,
                            "tick": tick})
        return len(self.events)

    def kinds(self, kind):
        return [e for e in self.events if e["kind"] == kind]


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeUtcnow:
    def __init__(self, when):
        self.when = when

    def __call__(self):
        return self.when


class FakeTransport:
    """A scripted transport: per-provider behaviour, recording
    every call's (provider name, timeout). A behaviour is a
    reply string, a ModelCallError to raise, or a callable
    returning one of those."""

    def __init__(self, behaviour):
        # behaviour: dict provider name -> behaviour, or a single
        # behaviour for every provider.
        self.behaviour = behaviour
        self.calls = []

    def __call__(self, provider, messages, timeout):
        self.calls.append((provider.name, timeout))
        behaviour = self.behaviour
        if isinstance(behaviour, dict):
            behaviour = behaviour.get(provider.name)
        if callable(behaviour):
            behaviour = behaviour(provider, messages, timeout)
        if isinstance(behaviour, ModelCallError):
            raise behaviour
        if behaviour is None:
            raise AssertionError(
                f"no behaviour for provider {provider.name}")
        return behaviour

    def provider_names(self):
        return [name for name, _ in self.calls]


def _decider(journal=None, transport=None, clock=None,
             utcnow=None, **kw):
    return ModelDecider(
        journal if journal is not None else FakeJournal(),
        transport=transport, clock=clock, utcnow=utcnow, **kw)


class TestParseModelReplyMoved(unittest.TestCase):
    """The malformed-input table, carried over from the driver's
    tests: parse_model_reply moved into the package, behaviour
    unchanged — plus the live-play fields pass through."""

    def test_valid_reply(self):
        reasoning, actions = parse_model_reply(
            '{"reasoning": "brew", "actions": [{"action": "query", '
            '"kwargs": {"route": "/v1/stocks"}, "reason": "check"}]}')
        self.assertEqual(reasoning, "brew")
        self.assertEqual(actions, [{"action": "query",
                                    "kwargs": {"route": "/v1/stocks"},
                                    "reason": "check"}])

    def test_fenced_block(self):
        text = ("```json\n{\"reasoning\": \"\", "
                "\"actions\": []}\n```")
        reasoning, actions = parse_model_reply(text)
        self.assertEqual((reasoning, actions), ("", []))

    def test_prose_wrapped_json(self):
        text = ('Here is my plan: {"reasoning": "dig", "actions": '
                '[{"action": "dig_to_completion", "kwargs": {}}]} '
                'Hope that helps.')
        reasoning, actions = parse_model_reply(text)
        self.assertEqual(reasoning, "dig")
        self.assertEqual(len(actions), 1)

    def test_non_dict_kwargs_raises(self):
        text = '{"actions": [{"action": "query", ' \
            '"kwargs": ["/v1/stocks"]}]}'
        with self.assertRaises(ValueError):
            parse_model_reply(text)

    def test_non_string_action_raises(self):
        text = '{"actions": [{"action": ["query"], "kwargs": {}}]}'
        with self.assertRaises(ValueError):
            parse_model_reply(text)

    def test_non_list_actions_raises(self):
        with self.assertRaises(ValueError):
            parse_model_reply(
                '{"actions": {"action": "query"}}')

    def test_non_object_reply_raises(self):
        with self.assertRaises(ValueError):
            parse_model_reply('[{"action": "query"}]')

    def test_reply_not_json_raises(self):
        with self.assertRaises(ValueError):
            parse_model_reply("no json here at all")

    def test_malformed_action_skipped(self):
        text = ('{"actions": [42, {"nope": true}, '
                '{"action": "query", "kwargs": {}}]}')
        _reasoning, actions = parse_model_reply(text)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["action"], "query")

    def test_missing_kwargs_defaults_to_empty_dict(self):
        _reasoning, actions = parse_model_reply(
            '{"actions": [{"action": "query"}]}')
        self.assertEqual(actions[0]["kwargs"], {})

    def test_live_fields_pass_through_when_present(self):
        _reasoning, actions = parse_model_reply(_reply(_action(
            "queue_job", kwargs={"building_id": 1, "job": "brew"},
            priority=1, domain="needs", goal_key="drink:brew")))
        self.assertEqual(actions[0]["priority"], 1)
        self.assertEqual(actions[0]["domain"], "needs")
        self.assertEqual(actions[0]["goal_key"], "drink:brew")

    def test_live_fields_absent_when_not_given(self):
        _reasoning, actions = parse_model_reply(_reply(_action(
            "queue_job", kwargs={"building_id": 1, "job": "brew"})))
        self.assertNotIn("priority", actions[0])
        self.assertNotIn("domain", actions[0])
        self.assertNotIn("goal_key", actions[0])


class TestCompactCatalogCompleteness(unittest.TestCase):
    """P3, live path: the compact catalog the live decider sends
    must contain every action in ACTIONS — queue_job and
    set_farm_crop included — with nothing omitted. The size is
    measured here, not trusted from a comment."""

    def test_compact_catalog_contains_every_action(self):
        from dfagent_harness.actions import ACTIONS
        text, omitted = compact_catalog_text()
        payload = json.loads(text)
        names = {a["name"] for a in payload["actions"]}
        self.assertEqual(names, set(ACTIONS))
        self.assertEqual(omitted, [])
        self.assertNotIn("omitted_actions", payload)
        self.assertIn("queue_job", names)
        self.assertIn("set_farm_crop", names)

    def test_compact_catalog_size_measured(self):
        text, _omitted = compact_catalog_text()
        # 24 actions at the time of writing; the cap is 32000.
        # If the catalog grows past the cap this fails and the
        # cap choice must be re-measured, not silently kept.
        self.assertLess(len(text), 32000)
        self.assertGreater(len(text), 20000)


class TestModelDeciderValidation(unittest.TestCase):
    """The validator: model output into Decision objects, with
    the rejections journaled, never silent."""

    def _decide(self, reply, journal=None, **kw):
        journal = journal if journal is not None else FakeJournal()
        transport = FakeTransport(reply)
        decider = _decider(journal, transport, FakeClock(), **kw)
        attempt = decider.decide(SNAPSHOT, tick=1000)
        return attempt, journal, transport

    def test_valid_action_becomes_decision(self):
        attempt, _journal, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": 3, "job": "brew"},
            reason="drink low", priority=2, domain="needs",
            goal_key="drink:brew")))
        self.assertEqual(attempt.decider, "llm:qwen3.6-35b")
        self.assertIsNone(attempt.fallback_reason)
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain, d.action,
                          d.goal_key),
                         (2, "needs", "queue_job", "drink:brew"))
        self.assertEqual(d.kwargs,
                         {"building_id": 3, "job": "brew"})

    def test_bad_priority_defaults_to_3_with_note(self):
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": 3, "job": "brew"},
            priority=9, domain="needs", goal_key="drink:brew")),
            journal=journal)
        self.assertEqual(attempt.decisions[0].priority, 3)
        self.assertEqual(len(journal.kinds("model_validation")), 1)

    def test_bad_domain_defaults_to_production(self):
        attempt, journal, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": 3, "job": "brew"},
            priority=2, domain="war", goal_key="drink:brew")))
        self.assertEqual(attempt.decisions[0].domain, "production")
        self.assertEqual(len(journal.kinds("model_validation")), 1)

    def test_missing_goal_key_derived_from_action_and_kwargs(self):
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": 3, "job": "brew"},
            priority=2, domain="needs")))
        key = attempt.decisions[0].goal_key
        self.assertTrue(key.startswith("queue_job:"))
        self.assertEqual(len(key), len("queue_job:") + 8)
        # Stable: the same action + kwargs derive the same key.
        attempt2, _j2, _t2 = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": 3, "job": "brew"},
            priority=2, domain="needs")))
        self.assertEqual(attempt2.decisions[0].goal_key, key)

    def test_unknown_action_rejected(self):
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(
            _action("teleport_dwarves", kwargs={},
                    priority=1, domain="needs", goal_key="x"),
            _action("queue_job",
                    kwargs={"building_id": 3, "job": "brew"},
                    priority=2, domain="needs",
                    goal_key="drink:brew")), journal=journal)
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(attempt.decisions[0].action, "queue_job")
        rejected = journal.kinds("model_action_rejected")
        self.assertEqual(len(rejected), 1)
        self.assertIn("teleport_dwarves", rejected[0]["detail"])

    def test_query_and_task_actions_rejected(self):
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(
            _action("query", kwargs={"route": "/v1/stocks"},
                    priority=1, domain="needs", goal_key="q"),
            _action("task:brew", kwargs={},
                    priority=1, domain="needs", goal_key="t"),
            _action("queue_job",
                    kwargs={"building_id": 3, "job": "brew"},
                    priority=2, domain="needs",
                    goal_key="drink:brew")), journal=journal)
        self.assertEqual(
            [d.action for d in attempt.decisions], ["queue_job"])
        self.assertEqual(
            len(journal.kinds("model_action_rejected")), 2)

    def test_unknown_kwarg_rejected(self):
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job",
            kwargs={"building_id": 3, "job": "brew", "frobnicate": 1},
            priority=2, domain="needs", goal_key="drink:brew")),
            journal=journal)
        self.assertIsNone(attempt.decisions)
        self.assertEqual(attempt.fallback_reason,
                         "all_actions_invalid")
        self.assertEqual(
            len(journal.kinds("model_action_rejected")), 1)

    def test_missing_required_param_rejected(self):
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": 3},
            priority=2, domain="needs", goal_key="drink:brew")))
        self.assertEqual(attempt.fallback_reason,
                         "all_actions_invalid")

    def test_daemon_kwargs_stripped_not_rejected(self):
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job",
            kwargs={"building_id": 3, "job": "brew",
                    "placement": {"x": 1}, "from_pos": [1, 2, 3],
                    "state": {}},
            priority=2, domain="needs", goal_key="drink:brew")))
        self.assertEqual(len(attempt.decisions), 1)
        self.assertNotIn("placement", attempt.decisions[0].kwargs)
        self.assertNotIn("from_pos", attempt.decisions[0].kwargs)
        self.assertNotIn("state", attempt.decisions[0].kwargs)

    def test_empty_reply_is_idle_not_failure(self):
        attempt, journal, _t = self._decide(
            _reply())
        self.assertEqual(attempt.decider, "llm:qwen3.6-35b")
        self.assertEqual(attempt.decisions, [])
        self.assertIsNone(attempt.fallback_reason)
        self.assertEqual(journal.kinds("model_failure"), [])

    def test_decisions_sorted_by_priority_then_domain(self):
        attempt, _j, _t = self._decide(_reply(
            _action("queue_job",
                    kwargs={"building_id": 4, "job": "brew"},
                    priority=3, domain="expansion",
                    goal_key="e"),
            _action("queue_job",
                    kwargs={"building_id": 3, "job": "cook"},
                    priority=1, domain="production",
                    goal_key="p"),
            _action("queue_job",
                    kwargs={"building_id": 3, "job": "brew"},
                    priority=1, domain="needs",
                    goal_key="n")))
        self.assertEqual(
            [d.goal_key for d in attempt.decisions],
            ["n", "p", "e"])


class TestModelDeciderDig(unittest.TestCase):
    """The dig site comes from the daemon, never the model."""

    def _decide(self, reply, dig_site, **kw):
        journal = FakeJournal()
        transport = FakeTransport(reply)
        decider = _decider(journal, transport, FakeClock(), **kw)
        attempt = decider.decide(SNAPSHOT, tick=1000,
                                 dig_site=dig_site, **kw)
        return attempt, journal

    def _dig_reply(self, **kw):
        return _reply(_action(
            "dig_to_completion",
            kwargs={"box": [1, 1, 1, 9, 9, 1], "mode": "channel",
                    "entrance": [1, 1], "allow_cavern": True},
            priority=5, domain="expansion", goal_key="expansion:dig",
            **kw))

    def test_dig_rewritten_from_derived_site(self):
        site = {"stairs": (97, 97, 175), "room": (94, 94, 174, 100,
                                                    100, 174),
                "surface_z": 175, "stage": "room"}
        attempt, _j = self._decide(self._dig_reply(), site)
        self.assertEqual(len(attempt.decisions), 1)
        kwargs = attempt.decisions[0].kwargs
        self.assertEqual(kwargs["box"], [94, 94, 174, 100, 100, 174])
        self.assertEqual(kwargs["mode"], "dig")
        self.assertEqual(kwargs["entrance"], [97, 97])
        self.assertEqual(kwargs["surface_z"], 175)
        self.assertNotIn("allow_cavern", kwargs)
        self.assertNotIn("allow_new_entrance", kwargs)

    def test_dig_down_stair_stage(self):
        site = {"stairs": (97, 97, 175), "surface_z": 175}
        attempt, _j = self._decide(self._dig_reply(), site)
        kwargs = attempt.decisions[0].kwargs
        self.assertEqual(kwargs["box"], [97, 97, 175, 97, 97, 175])
        self.assertEqual(kwargs["mode"], "down-stair")

    def test_dig_upstairs_stage(self):
        site = {"stairs": (97, 97, 175), "surface_z": 175,
                "stage": "upstairs"}
        attempt, _j = self._decide(self._dig_reply(), site)
        kwargs = attempt.decisions[0].kwargs
        self.assertEqual(kwargs["box"], [97, 97, 174, 97, 97, 174])
        self.assertEqual(kwargs["mode"], "up-stair")

    def test_designate_dig_gets_only_box_and_mode(self):
        # designate_dig takes only box + mode: the rewrite must
        # not stuff surface_z / entrance onto it, or the
        # validator's own unknown-parameter check would reject
        # the action it just rewrote.
        site = {"stairs": (97, 97, 175), "surface_z": 175,
                "stage": "room",
                "room": (94, 94, 174, 100, 100, 174)}
        reply = _reply(_action(
            "designate_dig",
            kwargs={"box": [1, 1, 1, 9, 9, 1], "mode": "channel"},
            priority=5, domain="expansion", goal_key="expansion:dig"))
        attempt, _j = self._decide(reply, site)
        self.assertEqual(len(attempt.decisions), 1)
        kwargs = attempt.decisions[0].kwargs
        self.assertEqual(kwargs["box"], [94, 94, 174, 100, 100, 174])
        self.assertEqual(kwargs["mode"], "dig")
        self.assertNotIn("surface_z", kwargs)
        self.assertNotIn("entrance", kwargs)

    def test_dig_without_site_rejected(self):
        attempt, journal = self._decide(self._dig_reply(), None)
        self.assertEqual(attempt.fallback_reason,
                         "all_actions_invalid")
        self.assertEqual(
            len(journal.kinds("model_action_rejected")), 1)

    # The S1 deep site, live 2026-12-02 (gap register G4: the
    # deep dig decisions 202/205/210): deep_xy (91, 95), the dug
    # room at z54, the deep room [88, 92, 53, 90, 98, 53]. The
    # shallow room box is the same footprint one level up (the
    # deep room was derived one level below it); the stair column
    # follows the shallow-machine convention (one level above the
    # room, inside its footprint).
    def _deep_site(self, deep_stage, **overrides):
        site = {"stairs": (90, 95, 55),
                "room": [88, 92, 54, 90, 98, 54],
                "surface_z": 175, "deep": True,
                "deep_stage": deep_stage,
                "deep_xy": (91, 95),
                "deep_room": [88, 92, 53, 90, 98, 53]}
        site.update(overrides)
        return site

    def test_deep_dig_down_stair_stage(self):
        # G5: deep_stairs -> down-stair at deep_xy, room_z
        # (S1 decision 202: [91, 95, 54] ok=1).
        attempt, _j = self._decide(
            self._dig_reply(), self._deep_site("deep_stairs"))
        self.assertEqual(len(attempt.decisions), 1)
        kwargs = attempt.decisions[0].kwargs
        self.assertEqual(kwargs["box"], [91, 95, 54, 91, 95, 54])
        self.assertEqual(kwargs["mode"], "down-stair")
        self.assertEqual(kwargs["entrance"], [90, 95])
        self.assertEqual(kwargs["surface_z"], 175)
        self.assertNotIn("allow_cavern", kwargs)
        self.assertNotIn("allow_new_entrance", kwargs)

    def test_deep_dig_upstairs_stage(self):
        # G5: deep_upstairs -> up-stair at deep_xy, room_z - 1
        # (S1 decision 205: [91, 95, 53] ok=1).
        attempt, _j = self._decide(
            self._dig_reply(), self._deep_site("deep_upstairs"))
        self.assertEqual(len(attempt.decisions), 1)
        kwargs = attempt.decisions[0].kwargs
        self.assertEqual(kwargs["box"], [91, 95, 53, 91, 95, 53])
        self.assertEqual(kwargs["mode"], "up-stair")

    def test_deep_dig_room_stage(self):
        # G5: deep_room -> dig the deep_room box (S1 decision
        # 210: [88, 92, 53, 90, 98, 53] ok=1).
        attempt, _j = self._decide(
            self._dig_reply(), self._deep_site("deep_room"))
        self.assertEqual(len(attempt.decisions), 1)
        kwargs = attempt.decisions[0].kwargs
        self.assertEqual(kwargs["box"], [88, 92, 53, 90, 98, 53])
        self.assertEqual(kwargs["mode"], "dig")
        self.assertEqual(kwargs["entrance"], [90, 95])
        self.assertEqual(kwargs["surface_z"], 175)

    def test_deep_designate_dig_gets_only_box_and_mode(self):
        # designate_dig takes only box + mode, like the shallow
        # room stage: the rewrite must not stuff surface_z /
        # entrance onto it.
        reply = _reply(_action(
            "designate_dig",
            kwargs={"box": [1, 1, 1, 9, 9, 1], "mode": "channel"},
            priority=5, domain="expansion", goal_key="expansion:dig"))
        attempt, _j = self._decide(
            reply, self._deep_site("deep_room"))
        self.assertEqual(len(attempt.decisions), 1)
        kwargs = attempt.decisions[0].kwargs
        self.assertEqual(kwargs["box"], [88, 92, 53, 90, 98, 53])
        self.assertEqual(kwargs["mode"], "dig")
        self.assertNotIn("surface_z", kwargs)
        self.assertNotIn("entrance", kwargs)

    def test_deep_dig_malformed_site_rejected(self):
        # Malformed-input table (AGENTS.md): every malformed
        # deep site fails closed with a model_action_rejected
        # event — never a blind dig.
        missing_stage = self._deep_site("deep_stairs")
        del missing_stage["deep_stage"]
        cases = [
            ("missing deep_stage", missing_stage),
            ("unknown deep_stage",
             self._deep_site("deep_cellars")),
            ("deep_stage None",
             self._deep_site(None)),
            ("deep_xy too short",
             self._deep_site("deep_stairs", deep_xy=(91,))),
            ("deep_xy non-int",
             self._deep_site("deep_stairs", deep_xy=("91", 95))),
            ("deep_xy bool",
             self._deep_site("deep_stairs", deep_xy=(91, True))),
            ("deep_xy missing",
             self._deep_site("deep_stairs", deep_xy=None)),
            ("deep_room too short",
             self._deep_site("deep_room",
                             deep_room=[88, 92, 53, 90, 98])),
            ("deep_room non-int",
             self._deep_site("deep_room",
                             deep_room=[88, 92, 53, 90, 98, "53"])),
            ("deep_room bool",
             self._deep_site("deep_room",
                             deep_room=[88, 92, 53, 90, 98, True])),
            ("deep_room missing",
             self._deep_site("deep_room", deep_room=None)),
            ("shallow room too short for a stair stage",
             self._deep_site("deep_stairs",
                             room=[88, 92, 54, 90, 98])),
            ("shallow room missing for a stair stage",
             self._deep_site("deep_upstairs", room=None)),
        ]
        for label, site in cases:
            with self.subTest(label):
                attempt, journal = self._decide(self._dig_reply(),
                                                site)
                self.assertEqual(attempt.fallback_reason,
                                 "all_actions_invalid")
                self.assertEqual(
                    len(journal.kinds("model_action_rejected")), 1)


class TestLiveSystemPrompt(unittest.TestCase):
    """live_system_prompt() strips the M1-driver lines that
    contradict the live-play addendum; the M1 prompts stay
    byte-identical."""

    def test_live_prompt_has_no_6_action_cap_or_query(self):
        prompt = live_system_prompt()
        self.assertNotIn("6 actions", prompt)
        self.assertNotIn("6-action limit", prompt)
        self.assertNotIn('use a "query" action', prompt)
        self.assertNotIn("/v1/wiki", prompt)
        self.assertNotIn("ask for it with a query", prompt)
        # The addendum still carries the live rules.
        self.assertIn("at most 2 actions", prompt)
        self.assertIn('Do NOT use "query" actions', prompt)

    def test_m1_prompts_untouched(self):
        self.assertIn("At most 6 actions per turn", SYSTEM_PROMPT)
        self.assertIn('use a "query" action', SYSTEM_PROMPT)
        self.assertIn("ask for it with a query", SYSTEM_PROMPT)
        self.assertIn("At most 6 actions per turn",
                      SYSTEM_PROMPT_KNOWLEDGE)
        self.assertIn('use a "query" action',
                      SYSTEM_PROMPT_KNOWLEDGE)


class TestModelDeciderBudgetAndBreaker(unittest.TestCase):
    """The §2.5 contract, with a fake transport and fake clock:
    15 s budget, 10 s first call, one 5 s parse retry, no
    transport retries, 3-strike 10-minute breaker, 429 provider
    switch, 401 hard error, 5-strike misbehaving."""

    def test_first_call_timeout_is_10s(self):
        transport = FakeTransport(_reply())
        decider = _decider(FakeJournal(), transport, FakeClock())
        decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(transport.calls[0][1], 10.0)

    def test_transport_timeout_falls_back(self):
        journal = FakeJournal()
        transport = FakeTransport(
            ModelCallError("timeout", "transport", "timed out"))
        decider = _decider(journal, transport, FakeClock())
        attempt = decider.decide(SNAPSHOT, tick=1)
        self.assertIsNone(attempt.decisions)
        self.assertEqual(attempt.decider, "rule")
        self.assertEqual(attempt.fallback_reason, "timeout")
        self.assertEqual(len(transport.calls), 1)
        failures = journal.kinds("model_failure")
        self.assertEqual(len(failures), 1)
        self.assertIn("timeout", failures[0]["detail"])

    def test_three_transport_failures_open_breaker_for_10_minutes(self):
        journal = FakeJournal()
        clock = FakeClock()
        transport = FakeTransport(
            ModelCallError("timeout", "transport", "timed out"))
        decider = _decider(journal, transport, clock)
        for tick in (1, 2, 3):
            self.assertEqual(
                decider.decide(SNAPSHOT, tick=tick).fallback_reason,
                "timeout")
        self.assertEqual(len(transport.calls), 3)
        # Breaker open: no model call, rule tick with the breaker
        # reason — and the breaker is NOT extended by the tick.
        attempt = decider.decide(SNAPSHOT, tick=4)
        self.assertEqual(attempt.fallback_reason,
                         "circuit_breaker_open")
        self.assertEqual(len(transport.calls), 3)
        attempt = decider.decide(SNAPSHOT, tick=5)
        self.assertEqual(attempt.fallback_reason,
                         "circuit_breaker_open")
        self.assertEqual(len(transport.calls), 3)
        # 10 minutes later: one probe call. It fails, so the
        # breaker re-opens for another 10 minutes.
        clock.advance(601)
        attempt = decider.decide(SNAPSHOT, tick=6)
        self.assertEqual(attempt.fallback_reason, "timeout")
        self.assertEqual(len(transport.calls), 4)
        attempt = decider.decide(SNAPSHOT, tick=7)
        self.assertEqual(attempt.fallback_reason,
                         "circuit_breaker_open")
        self.assertEqual(len(transport.calls), 4)
        # A probe success closes the breaker: the next tick calls
        # the model again.
        clock.advance(601)
        transport.behaviour = _reply()
        attempt = decider.decide(SNAPSHOT, tick=8)
        self.assertEqual(attempt.decider, "llm:qwen3.6-35b")
        self.assertEqual(len(transport.calls), 5)
        attempt = decider.decide(SNAPSHOT, tick=9)
        self.assertEqual(attempt.decider, "llm:qwen3.6-35b")
        self.assertEqual(len(transport.calls), 6)

    def test_five_hundred_counts_as_transport(self):
        journal = FakeJournal()
        clock = FakeClock()
        transport = FakeTransport(
            ModelCallError("http_500", "transport", "HTTP 500"))
        decider = _decider(journal, transport, clock)
        for _ in range(3):
            decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(len(transport.calls), 3)
        self.assertEqual(
            decider.decide(SNAPSHOT, tick=2).fallback_reason,
            "circuit_breaker_open")

    def test_freeinference_429_switches_to_freepi_same_attempt(self):
        journal = FakeJournal()
        utcnow = FakeUtcnow(datetime(2026, 12, 2, 12, 0,
                                     tzinfo=timezone.utc))
        transport = FakeTransport({
            "freeinference": ModelCallError(
                "http_429", "rate_limited", "allowance exhausted"),
            "freepi": _reply(_action(
                "queue_job", kwargs={"building_id": 3, "job": "brew"},
                priority=2, domain="needs", goal_key="drink:brew")),
        })
        decider = _decider(journal, transport, FakeClock(),
                           utcnow=utcnow)
        attempt = decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(attempt.decider,
                         "llm:deepseek-v4.1-flash-1017")
        self.assertEqual(attempt.provider, "freepi")
        self.assertEqual(transport.provider_names(),
                         ["freeinference", "freepi"])
        # Switched for the rest of the day: the next tick goes
        # straight to Free Pi.
        transport.calls.clear()
        attempt = decider.decide(SNAPSHOT, tick=2)
        self.assertEqual(attempt.decider,
                         "llm:deepseek-v4.1-flash-1017")
        self.assertEqual(transport.provider_names(), ["freepi"])

    def test_freeinference_429_reprobed_at_0005_utc(self):
        utcnow = FakeUtcnow(datetime(2026, 12, 2, 12, 0,
                                     tzinfo=timezone.utc))
        transport = FakeTransport({
            "freeinference": ModelCallError(
                "http_429", "rate_limited", "allowance exhausted"),
            "freepi": _reply(),
        })
        decider = _decider(FakeJournal(), transport, FakeClock(),
                           utcnow=utcnow)
        decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(decider._primary_provider().name, "freepi")
        # 00:04 UTC next day: still suspended.
        utcnow.when = datetime(2026, 12, 3, 0, 4,
                               tzinfo=timezone.utc)
        self.assertEqual(decider._primary_provider().name, "freepi")
        # 00:05 UTC: FreeInference is primary again.
        utcnow.when = datetime(2026, 12, 3, 0, 5,
                               tzinfo=timezone.utc)
        self.assertEqual(decider._primary_provider().name,
                         "freeinference")

    def test_freepi_concurrent_429_counts_as_transport(self):
        journal = FakeJournal()
        clock = FakeClock()
        transport = FakeTransport(
            ModelCallError("http_429_concurrent", "transport",
                           "concurrent"))
        decider = _decider(journal, transport, clock)
        for _ in range(3):
            self.assertEqual(
                decider.decide(SNAPSHOT, tick=1).fallback_reason,
                "http_429_concurrent")
        self.assertEqual(
            decider.decide(SNAPSHOT, tick=2).fallback_reason,
            "circuit_breaker_open")

    def test_401_is_hard_error_no_retry_no_breaker(self):
        journal = FakeJournal()
        clock = FakeClock()
        transport = FakeTransport(
            ModelCallError("http_401", "auth", "bad key"))
        decider = _decider(journal, transport, clock)
        for _ in range(4):
            attempt = decider.decide(SNAPSHOT, tick=1)
            self.assertEqual(attempt.fallback_reason, "http_401")
        # One call per tick, never a retry inside the attempt,
        # and no breaker: the 4th tick still calls the model.
        self.assertEqual(len(transport.calls), 4)
        self.assertEqual(len(journal.kinds("model_failure")), 4)

    def test_parse_failure_retries_once_with_5s_timeout(self):
        calls = []

        def behaviour(provider, messages, timeout):
            calls.append(timeout)
            if len(calls) == 1:
                return "this is not json"
            return _reply(_action(
                "queue_job", kwargs={"building_id": 3, "job": "brew"},
                priority=2, domain="needs", goal_key="drink:brew"))

        transport = FakeTransport(behaviour)
        decider = _decider(FakeJournal(), transport, FakeClock())
        attempt = decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(attempt.decider, "llm:qwen3.6-35b")
        self.assertEqual(calls, [10.0, 5.0])

    def test_second_parse_failure_ends_attempt_no_breaker(self):
        journal = FakeJournal()
        transport = FakeTransport("this is not json")
        decider = _decider(journal, transport, FakeClock())
        attempt = decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(attempt.fallback_reason, "parse_failure")
        self.assertEqual(len(transport.calls), 2)
        # No transport breaker: the next tick calls the model.
        attempt = decider.decide(SNAPSHOT, tick=2)
        self.assertEqual(attempt.fallback_reason, "parse_failure")
        self.assertEqual(len(transport.calls), 4)

    def test_five_misbehaving_ticks_journal_event(self):
        journal = FakeJournal()
        transport = FakeTransport("this is not json")
        decider = _decider(journal, transport, FakeClock())
        for tick in range(1, 6):
            decider.decide(SNAPSHOT, tick=tick)
        misbehaving = journal.kinds("model_misbehaving")
        self.assertEqual(len(misbehaving), 1)
        self.assertIn("5 consecutive", misbehaving[0]["detail"])

    def test_all_actions_invalid_does_not_open_breaker(self):
        journal = FakeJournal()
        transport = FakeTransport(_reply(_action(
            "teleport_dwarves", kwargs={}, priority=1,
            domain="needs", goal_key="x")))
        decider = _decider(journal, transport, FakeClock())
        for _ in range(3):
            attempt = decider.decide(SNAPSHOT, tick=1)
            self.assertEqual(attempt.fallback_reason,
                             "all_actions_invalid")
        # Still calling the model on the 4th tick: no breaker.
        self.assertEqual(len(transport.calls), 3)
        decider.decide(SNAPSHOT, tick=2)
        self.assertEqual(len(transport.calls), 4)

    def test_no_snapshot_never_calls_model(self):
        journal = FakeJournal()
        transport = FakeTransport(_reply())
        decider = _decider(journal, transport, FakeClock())
        attempt = decider.decide(None, tick=1)
        self.assertEqual(attempt.fallback_reason, "no_snapshot")
        self.assertEqual(transport.calls, [])

    def test_truncated_catalog_refuses_to_play(self):
        journal = FakeJournal()
        transport = FakeTransport(_reply())
        decider = _decider(journal, transport, FakeClock(),
                           catalog_text="{}", catalog_omitted=[
                               "queue_job"])
        attempt = decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(attempt.fallback_reason,
                         "catalog_incomplete")
        self.assertEqual(transport.calls, [])

    def test_success_resets_counters(self):
        journal = FakeJournal()
        clock = FakeClock()
        transport = FakeTransport(
            ModelCallError("timeout", "transport", "timed out"))
        decider = _decider(journal, transport, clock)
        decider.decide(SNAPSHOT, tick=1)
        decider.decide(SNAPSHOT, tick=2)
        self.assertEqual(decider._transport_failures, 2)
        transport.behaviour = _reply()
        attempt = decider.decide(SNAPSHOT, tick=3)
        self.assertEqual(attempt.decider, "llm:qwen3.6-35b")
        self.assertEqual(decider._transport_failures, 0)


class TestModelCallTiming(unittest.TestCase):
    """Per-call timing: every model-call attempt records a
    ``model_call_timing`` journal event (JSON detail) and a
    daemon log line — provider, kind, leg, wall timestamps,
    duration, outcome — so the live p90 is measurable from the
    journal. Timing never raises and never changes the §2.5
    contract: a failed call still records its timing."""

    def _timings(self, journal):
        return [json.loads(e["detail"])
                for e in journal.kinds("model_call_timing")]

    def test_successful_call_records_timing(self):
        journal = FakeJournal()
        clock = FakeClock()

        def behaviour(provider, messages, timeout):
            clock.advance(2.5)
            return _reply(_action(
                "queue_job",
                kwargs={"building_id": 3, "job": "brew"},
                priority=2, domain="needs", goal_key="drink:brew"))

        transport = FakeTransport(behaviour)
        decider = _decider(journal, transport, clock)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertEqual(attempt.decider, "llm:qwen3.6-35b")
        timings = self._timings(journal)
        self.assertEqual(len(timings), 1)
        event = timings[0]
        self.assertEqual(event["provider"], "freeinference")
        self.assertEqual(event["model"], "qwen3.6-35b")
        self.assertEqual(event["kind"], "first")
        self.assertEqual(event["leg"], "primary")
        self.assertEqual(event["outcome"], "ok")
        self.assertEqual(event["duration_ms"], 2500)
        self.assertEqual(event["timeout_s"], 10.0)
        self.assertIn("started_at", event)
        self.assertIn("ended_at", event)
        # The journal event carries the tick, and the same
        # record is a daemon log line.
        self.assertEqual(
            journal.kinds("model_call_timing")[0]["tick"], 1000)
        self.assertIn("model_call_timing", out.getvalue())
        self.assertIn('"duration_ms": 2500', out.getvalue())

    def test_timed_out_call_still_records_timing(self):
        journal = FakeJournal()
        clock = FakeClock()

        def behaviour(provider, messages, timeout):
            clock.advance(10.0)
            raise ModelCallError("timeout", "transport",
                                 "timed out")

        transport = FakeTransport(behaviour)
        decider = _decider(journal, transport, clock)
        attempt = decider.decide(SNAPSHOT, tick=7)
        self.assertEqual(attempt.fallback_reason, "timeout")
        timings = self._timings(journal)
        self.assertEqual(len(timings), 1)
        self.assertEqual(timings[0]["outcome"], "timeout")
        self.assertEqual(timings[0]["duration_ms"], 10000)
        self.assertEqual(timings[0]["kind"], "first")
        self.assertEqual(timings[0]["leg"], "primary")
        self.assertEqual(len(journal.kinds("model_failure")), 1)

    def test_parse_retry_records_each_call(self):
        journal = FakeJournal()
        clock = FakeClock()
        calls = {"n": 0}

        def behaviour(provider, messages, timeout):
            calls["n"] += 1
            if calls["n"] == 1:
                clock.advance(1.0)
                return "not json at all"
            clock.advance(2.0)
            return _reply()

        transport = FakeTransport(behaviour)
        decider = _decider(journal, transport, clock)
        attempt = decider.decide(SNAPSHOT, tick=9)
        self.assertEqual(attempt.decider, "llm:qwen3.6-35b")
        timings = self._timings(journal)
        self.assertEqual(len(timings), 2)
        self.assertEqual(
            [(t["kind"], t["outcome"], t["duration_ms"])
             for t in timings],
            [("first", "parse_failure", 1000),
             ("parse_retry", "ok", 2000)])
        self.assertTrue(all(t["leg"] == "primary"
                            for t in timings))

    def test_provider_fallback_leg_records_its_own_timing(self):
        journal = FakeJournal()
        clock = FakeClock()
        utcnow = FakeUtcnow(datetime(2026, 12, 2, 12, 0,
                                     tzinfo=timezone.utc))

        def behaviour(provider, messages, timeout):
            if provider.name == "freeinference":
                clock.advance(0.5)
                raise ModelCallError(
                    "http_429", "rate_limited",
                    "allowance exhausted")
            clock.advance(3.0)
            return _reply()

        transport = FakeTransport(behaviour)
        decider = _decider(journal, transport, clock,
                           utcnow=utcnow)
        attempt = decider.decide(SNAPSHOT, tick=11)
        self.assertEqual(attempt.decider,
                         "llm:deepseek-v4.1-flash-1017")
        timings = self._timings(journal)
        self.assertEqual(len(timings), 2)
        self.assertEqual(
            [(t["provider"], t["kind"], t["leg"], t["outcome"],
              t["duration_ms"]) for t in timings],
            [("freeinference", "first", "primary", "http_429",
              500),
             ("freepi", "fallback", "fallback", "ok", 3000)])

    def test_timing_never_raises_when_journal_fails(self):
        class BreakingJournal(FakeJournal):
            def log_event(self, kind, detail="", tick=None):
                raise RuntimeError("journal down")

        clock = FakeClock()
        transport = FakeTransport(
            ModelCallError("timeout", "transport", "timed out"))
        decider = _decider(BreakingJournal(), transport, clock)
        attempt = decider.decide(SNAPSHOT, tick=3)
        self.assertEqual(attempt.fallback_reason, "timeout")

    def test_unexpected_transport_error_records_truthful_outcome(self):
        journal = FakeJournal()
        clock = FakeClock()

        def behaviour(provider, messages, timeout):
            clock.advance(0.25)
            raise RuntimeError("boom")

        transport = FakeTransport(behaviour)
        decider = _decider(journal, transport, clock)
        with self.assertRaises(RuntimeError):
            decider.decide(SNAPSHOT, tick=5)
        timings = self._timings(journal)
        self.assertEqual(len(timings), 1)
        self.assertEqual(timings[0]["outcome"],
                         "error:RuntimeError")
        self.assertEqual(timings[0]["duration_ms"], 250)


class TestJournalDeciderSchema(unittest.TestCase):
    """Decisions table: decider + fallback_reason, backfill,
    and the NULL-fallback_reason data-bug enforcement."""

    def _decision(self):
        return Decision(2, "needs", "queue brew", "drink low",
                        "queue_job",
                        {"building_id": 3, "job": "brew"},
                        "drink:brew")

    def test_fresh_journal_rows_carry_decider(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "journal.db")
            journal.log_decision(self._decision(), tick=100,
                                 year=125, ok=True,
                                 decider="llm:qwen3.6-35b")
            journal.log_decision(self._decision(), tick=101,
                                 year=125, ok=True,
                                 decider="rule",
                                 fallback_reason="timeout")
            rows = journal.recent_decisions(limit=10)
            by_tick = {r["tick"]: r for r in rows}
            self.assertEqual(by_tick[100]["decider"],
                             "llm:qwen3.6-35b")
            self.assertIsNone(by_tick[100]["fallback_reason"])
            self.assertEqual(by_tick[101]["decider"], "rule")
            self.assertEqual(by_tick[101]["fallback_reason"],
                             "timeout")
            journal.close()

    def test_rule_row_without_fallback_reason_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "journal.db")
            with self.assertRaises(ValueError):
                journal.log_decision(self._decision(), tick=100,
                                     year=125, decider="rule")
            with self.assertRaises(ValueError):
                journal.log_decision(self._decision(), tick=100,
                                     year=125)
            journal.close()

    def test_llm_row_with_fallback_reason_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "journal.db")
            with self.assertRaises(ValueError):
                journal.log_decision(
                    self._decision(), tick=100, year=125,
                    decider="llm:qwen3.6-35b",
                    fallback_reason="timeout")
            with self.assertRaises(ValueError):
                journal.log_decision(
                    self._decision(), tick=100, year=125,
                    decider="bogus")
            journal.close()

    def test_migration_backfills_old_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.db"
            db = sqlite3.connect(str(path))
            db.executescript(
                "CREATE TABLE decisions ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " at REAL NOT NULL, tick INTEGER, year INTEGER,"
                " priority INTEGER NOT NULL, domain TEXT NOT NULL,"
                " decision TEXT NOT NULL, reason TEXT NOT NULL,"
                " action TEXT NOT NULL, goal_key TEXT NOT NULL,"
                " ok INTEGER, result TEXT, took_ms INTEGER,"
                " kwargs TEXT, status TEXT);"
                "CREATE TABLE daemon_events ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " at REAL NOT NULL, tick INTEGER,"
                " kind TEXT NOT NULL, detail TEXT);"
                "CREATE TABLE goals ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " name TEXT NOT NULL, expression TEXT NOT NULL,"
                " task TEXT NOT NULL,"
                " priority INTEGER NOT NULL DEFAULT 5,"
                " created_at REAL NOT NULL,"
                " done INTEGER NOT NULL DEFAULT 0);")
            db.execute(
                "INSERT INTO decisions (at, tick, year, priority,"
                " domain, decision, reason, action, goal_key, ok)"
                " VALUES (1, 100, 125, 2, 'needs', 'queue brew',"
                " 'drink low', 'queue_job', 'drink:brew', 1)")
            db.commit()
            db.close()
            journal = Journal(path)
            rows = journal.recent_decisions(limit=10)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["decider"], "rule")
            self.assertEqual(rows[0]["fallback_reason"],
                             "decider_rule")
            journal.close()

    def test_decisions_window_shows_provider_chain(self):
        row = {"id": 1, "tick": 100, "year": 125,
               "priority": 2, "domain": "needs",
               "decision": "queue brew", "reason": "drink low",
               "action": "queue_job",
               "kwargs": {"building_id": 3},
               "status": "executed", "ok": 1, "result": "ok",
               "took_ms": 12, "decider": "llm:qwen3.6-35b",
               "fallback_reason": None}
        view = _row_view(row)
        self.assertEqual(view["decider"], "llm:qwen3.6-35b")
        self.assertIsNone(view["fallback_reason"])
        row["decider"] = "rule"
        row["fallback_reason"] = "timeout"
        view = _row_view(row)
        self.assertEqual(view["decider"], "rule")
        self.assertEqual(view["fallback_reason"], "timeout")
        # A row without the column reads the old label.
        del row["decider"]
        del row["fallback_reason"]
        view = _row_view(row)
        self.assertEqual(view["decider"], "rule planner")


class TestDaemonConfigDecider(unittest.TestCase):
    def test_default_is_rule(self):
        self.assertEqual(DaemonConfig().decider, "rule")

    def test_from_dict_llm(self):
        cfg = DaemonConfig.from_dict({"decider": "llm"})
        self.assertEqual(cfg.decider, "llm")

    def test_invalid_decider_raises(self):
        with self.assertRaises(ValueError):
            DaemonConfig(decider="bogus")
        with self.assertRaises(ValueError):
            DaemonConfig.from_dict({"decider": "LLM"})


class _FakeDecider:
    """A ModelDecider double: returns the canned attempt."""

    def __init__(self, attempt):
        self.attempt = attempt
        self.calls = []

    def decide(self, snapshot_text, *, tick=None, dig_site=None,
               buildings=None):
        self.calls.append({"snapshot_text": snapshot_text,
                           "tick": tick, "dig_site": dig_site,
                           "buildings": buildings})
        return self.attempt


class TestPlannerHook(unittest.TestCase):
    """Planner.tick dispatches to the model decider and journals
    the tick's decider on every row."""

    def _journal(self, tmp):
        return Journal(Path(tmp) / "journal.db")

    def _state(self):
        return json.loads(FIXTURE.read_text())

    def test_llm_tick_journals_llm_decider(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            attempt = ModelAttempt(
                decisions=[Decision(
                    2, "needs", "log the drink", "drink low", "log",
                    {}, "drink:log")],
                decider="llm:qwen3.6-35b", fallback_reason=None)
            fake = _FakeDecider(attempt)
            planner = Planner(client=object(), journal=journal,
                              model_decider=fake)
            records = planner.tick(self._state(),
                                   snapshot_text=SNAPSHOT)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["status"], "logged")
            self.assertEqual(len(fake.calls), 1)
            self.assertEqual(fake.calls[0]["snapshot_text"],
                             SNAPSHOT)
            rows = journal.recent_decisions(limit=10)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["decider"],
                             "llm:qwen3.6-35b")
            self.assertIsNone(rows[0]["fallback_reason"])
            journal.close()

    def test_fallback_tick_runs_rule_decide(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            attempt = ModelAttempt(decisions=None, decider="rule",
                                   fallback_reason="timeout")
            fake = _FakeDecider(attempt)
            planner = Planner(client=object(), journal=journal,
                              model_decider=fake)
            log_decision = Decision(
                2, "needs", "log the drink", "drink low", "log",
                {}, "drink:log")
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[log_decision]) as rule_decide:
                records = planner.tick(self._state(),
                                       snapshot_text=SNAPSHOT)
            rule_decide.assert_called_once()
            self.assertEqual(len(records), 1)
            rows = journal.recent_decisions(limit=10)
            self.assertEqual(rows[0]["decider"], "rule")
            self.assertEqual(rows[0]["fallback_reason"], "timeout")
            journal.close()

    def test_rule_flag_tick_journals_decider_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            planner = Planner(client=object(), journal=journal)
            log_decision = Decision(
                2, "needs", "log the drink", "drink low", "log",
                {}, "drink:log")
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[log_decision]):
                planner.tick(self._state(),
                             snapshot_text=SNAPSHOT)
            rows = journal.recent_decisions(limit=10)
            self.assertEqual(rows[0]["decider"], "rule")
            self.assertEqual(rows[0]["fallback_reason"],
                             "decider_rule")
            journal.close()

    def test_decider_raising_falls_back_to_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)

            class RaisingDecider:
                def decide(self, *args, **kw):
                    raise RuntimeError("boom")

            planner = Planner(client=object(), journal=journal,
                              model_decider=RaisingDecider())
            log_decision = Decision(
                2, "needs", "log the drink", "drink low", "log",
                {}, "drink:log")
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[log_decision]):
                records = planner.tick(self._state(),
                                       snapshot_text=SNAPSHOT)
            self.assertEqual(len(records), 1)
            rows = journal.recent_decisions(limit=10)
            self.assertEqual(rows[0]["decider"], "rule")
            self.assertEqual(rows[0]["fallback_reason"],
                             "decider_error")
            journal.close()

    def test_fallback_without_reason_reads_decider_error(self):
        # A decider that returns a fallback with no reason is
        # itself a decider error — a rule row with a NULL
        # fallback_reason must never reach the journal.
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            attempt = ModelAttempt(decisions=None, decider="rule",
                                   fallback_reason=None)
            planner = Planner(client=object(), journal=journal,
                              model_decider=_FakeDecider(attempt))
            log_decision = Decision(
                2, "needs", "log the drink", "drink low", "log",
                {}, "drink:log")
            with mock.patch(
                    "dfagent_harness.planner.decide",
                    return_value=[log_decision]):
                records = planner.tick(self._state(),
                                       snapshot_text=SNAPSHOT)
            self.assertEqual(len(records), 1)
            rows = journal.recent_decisions(limit=10)
            self.assertEqual(rows[0]["decider"], "rule")
            self.assertEqual(rows[0]["fallback_reason"],
                             "decider_error")
            journal.close()


class TestRecordSnapshotReturnsText(unittest.TestCase):
    """_record_snapshot returns the assembled text for the
    decider — the design's "already-assembled snapshot" — and
    None when the snapshot failed."""

    def _daemon(self, tmp):
        return Daemon(config=DaemonConfig(), state_dir=Path(tmp))

    def _state(self):
        return {"status": {"year_tick": 1000, "year": 127,
                           "season": 0, "fort_name": "Test",
                           "population": 13},
                "units": {"citizens": []},
                "buildings": {"list": []}}

    def _snap(self, text):
        return {"text": text, "sections": {}, "tokens": 0,
                "wire_tokens": 0, "tick": 1000, "cuts": [],
                "suggestion": "", "cost": {}}

    def test_returns_assembled_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            try:
                with mock.patch(
                        "dfagent_harness.assembler.assemble",
                        return_value=self._snap("SNAP TEXT")), \
                        mock.patch(
                            "dfagent_harness.assembler."
                            "sample_daily_days",
                            return_value=[]):
                    text = daemon._record_snapshot(self._state())
            finally:
                daemon.journal.close()
                daemon.store.close()
            self.assertEqual(text, "SNAP TEXT")

    def test_assemble_failure_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon.server = None
            daemon.poller = None
            daemon.planner = None
            try:
                with mock.patch(
                        "dfagent_harness.assembler.assemble",
                        side_effect=RuntimeError("boom")), \
                        mock.patch(
                            "dfagent_harness.assembler."
                            "sample_daily_days",
                            return_value=[]):
                    text = daemon._record_snapshot(self._state())
            finally:
                daemon.journal.close()
                daemon.store.close()
            self.assertIsNone(text)


if __name__ == "__main__":
    unittest.main()

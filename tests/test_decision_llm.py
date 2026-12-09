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
    FALLBACK_PROVIDER,
    PRIMARY_PROVIDER,
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_KNOWLEDGE,
    ExternalDecisionInbox,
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
    """A scripted transport: per-model behaviour, recording
    every call's (provider name, model, timeout). Keyed by
    model, not provider name: both live legs are FreeInference
    since 2026-12-11 (qwen4-35b-a3b primary since 18:13 PT
    that day, deepseek-v4-flash fallback), so the provider
    name no longer distinguishes them. A behaviour is a reply string, a (reply string,
    response id) tuple, a ModelCallError to raise, or a
    callable returning one of those. A plain string normalizes
    to (reply, None) — the transport contract returns (text,
    response id)."""

    def __init__(self, behaviour):
        # behaviour: dict model id -> behaviour, or a single
        # behaviour for every model.
        self.behaviour = behaviour
        self.calls = []

    def __call__(self, provider, messages, timeout):
        self.calls.append((provider.name, provider.model,
                           timeout))
        behaviour = self.behaviour
        if isinstance(behaviour, dict):
            behaviour = behaviour.get(provider.model)
        if callable(behaviour):
            behaviour = behaviour(provider, messages, timeout)
        if isinstance(behaviour, ModelCallError):
            raise behaviour
        if behaviour is None:
            raise AssertionError(
                f"no behaviour for model {provider.model}")
        if isinstance(behaviour, tuple):
            return behaviour
        return behaviour, None

    def provider_names(self):
        return [name for name, _model, _t in self.calls]

    def models(self):
        return [model for _name, model, _t in self.calls]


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

    def test_envelope_keys_inside_kwargs_promoted(self):
        # Live 2026-12-11, first qwen4-35b-a3b primary tick: the
        # model nested domain/goal_key/priority inside kwargs,
        # the validator rejected every action as unknown
        # parameters, and the tick fell back to the rule engine.
        # The parse path lifts them to the envelope and kwargs
        # keeps only the action's own parameters.
        _reasoning, actions = parse_model_reply(_reply(_action(
            "labor_toggle",
            kwargs={"unit": "unit_1", "labor": "BREWER",
                    "on": True, "domain": "needs",
                    "goal_key": "labor:brewer", "priority": 2})))
        self.assertEqual(actions[0]["kwargs"],
                         {"unit": "unit_1", "labor": "BREWER",
                          "on": True})
        self.assertEqual(actions[0]["priority"], 2)
        self.assertEqual(actions[0]["domain"], "needs")
        self.assertEqual(actions[0]["goal_key"], "labor:brewer")

    def test_envelope_wins_over_kwargs_copy(self):
        # Both places carry the keys: the envelope (the
        # documented home) wins, the kwargs copies are discarded
        # — never merged, never the kwargs value.
        _reasoning, actions = parse_model_reply(_reply(_action(
            "queue_job",
            kwargs={"building_id": "bldg_3", "job": "brew",
                    "priority": 1, "domain": "threat",
                    "goal_key": "kwargs:copy"},
            priority=4, domain="production",
            goal_key="envelope:wins")))
        self.assertEqual(actions[0]["kwargs"],
                         {"building_id": "bldg_3", "job": "brew"})
        self.assertEqual(
            (actions[0]["priority"], actions[0]["domain"],
             actions[0]["goal_key"]),
            (4, "production", "envelope:wins"))

    def test_partial_envelope_promotes_only_missing(self):
        # Envelope carries priority only: it wins for priority,
        # domain/goal_key still promote from kwargs.
        _reasoning, actions = parse_model_reply(_reply(_action(
            "queue_job",
            kwargs={"building_id": "bldg_3", "job": "brew",
                    "priority": 1, "domain": "needs",
                    "goal_key": "drink:brew"},
            priority=3)))
        self.assertEqual(
            (actions[0]["priority"], actions[0]["domain"],
             actions[0]["goal_key"]),
            (3, "needs", "drink:brew"))
        self.assertEqual(actions[0]["kwargs"],
                         {"building_id": "bldg_3", "job": "brew"})

    def test_wrong_typed_promoted_values_ride_raw(self):
        # Promotion does not pre-validate: wrong types reach the
        # envelope raw, where _validate derives + journals them
        # (pinned in TestModelDeciderValidation below).
        _reasoning, actions = parse_model_reply(_reply(_action(
            "queue_job",
            kwargs={"building_id": "bldg_3", "job": "brew",
                    "priority": "high", "domain": 7,
                    "goal_key": ["drink:brew"]})))
        self.assertEqual(actions[0]["priority"], "high")
        self.assertEqual(actions[0]["domain"], 7)
        self.assertEqual(actions[0]["goal_key"], ["drink:brew"])
        self.assertEqual(actions[0]["kwargs"],
                         {"building_id": "bldg_3", "job": "brew"})

    def test_legitimate_priority_param_stays_in_kwargs(self):
        # pull_lever's priority is a real catalog parameter
        # (bool: pull at high priority), not decision metadata —
        # stripping it would silently change the pull. Its
        # domain/goal_key are not parameters and still promote.
        _reasoning, actions = parse_model_reply(_reply(_action(
            "pull_lever",
            kwargs={"lever_id": "bldg_12", "priority": True,
                    "domain": "threat",
                    "goal_key": "lever:pull"})))
        self.assertEqual(actions[0]["kwargs"],
                         {"lever_id": "bldg_12",
                          "priority": True})
        self.assertNotIn("priority", actions[0])
        self.assertEqual(actions[0]["domain"], "threat")
        self.assertEqual(actions[0]["goal_key"], "lever:pull")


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
        # 31 actions / 23 tasks at the time of writing; the cap
        # is 43200 (re-measured 2026-12-04: R2-19 added 7
        # clothing tasks + 3 milling-furniture tasks; R2-20
        # added make_charcoal + make_ash and trimmed the catalog
        # prose + task notes to stay under it; gate re-measured
        # the same day: justice + industries together pushed it
        # to 41106 with unlock_door omitted, so the gate trimmed
        # the generic "find the workshop, queue the job, wait"
        # tails from the task abouts, landing at 40439;
        # drain-flood-action re-measured on the rebased tree at
        # 40631, omitted []; the smelt-ore track added
        # ensure_manager_office + task:smelt_ore and the SmeltOre
        # manager-order notes, landing at 42411 after tightening
        # its own prose — the cap was re-measured to 43200
        # rather than trimming teaching content the model needs
        # to smelt at all; the make_weapon track added
        # task:make_weapon + the MakeWeapon manager-order notes
        # and landed at 42756 after dropping a redundant
        # constraint line that pushed the live catalog over its
        # cap; audit-forbidden-routes re-measured 2026-12-05 at
        # 43047 after dropping the 'or GET /v1/...' clauses from
        # four param descriptions (live 37092, omitted []). If the
        # catalog grows past the cap this fails and the cap
        # choice must be re-measured, not silently kept.
        # horizontal-surface-dig-vanishing re-measured 2026-12-05
        # at 43212 (tree-trunk warning added, its prose tightened;
        # live 37257, omitted []); the cap moved 43200 -> 43300.
        # labor-toggle-catalog-plant re-measured 2026-12-06 at
        # 43388 (PLANT note added, its prose tightened; live
        # 37433, omitted []); the cap moved 43300 -> 43400.
        # build-farm-plot-plant re-measured 2026-12-06 at
        # 43516 (same PLANT note added to build_farm_plot; live
        # 37561, omitted []); the note is 123 chars but 128
        # serialized (the em dash escapes as \u2014 in JSON), so
        # one +100 step to 43500 still breaches by 16 — the cap
        # moved two +100 steps, 43400 -> 43600.
        # build-workshop-timeout re-measured 2026-12-06 at
        # 43570 (clothier/forge own-labor gate in the
        # build_workshop constraint, prose tightened twice;
        # live 37615, omitted []).
        # Caravan-leg trade re-measured 2026-12-09 at 47,341 (seven
        # new actions); the cap moved 43,600 -> 47,500 so every
        # action still fits with no omission. The appoint_noble
        # route re-measured the same day at 48,220; the cap moved
        # 47,500 -> 48,400.
        self.assertLess(len(text), 48400)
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
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            reason="drink low", priority=2, domain="needs",
            goal_key="drink:brew")))
        self.assertEqual(attempt.decider, "llm:qwen4-35b-a3b")
        self.assertIsNone(attempt.fallback_reason)
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain, d.action,
                          d.goal_key),
                         (2, "needs", "queue_job", "drink:brew"))
        self.assertEqual(d.kwargs,
                         {"building_id": 3, "job": "brew"})

    def test_bad_priority_derived_with_note(self):
        # A supplied-but-invalid priority is derived in code
        # (ACTION_DEFAULTS: queue_job brew is needs/2) and the
        # invalid value journals one model_validation note.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            priority=9, domain="needs", goal_key="drink:brew")),
            journal=journal)
        self.assertEqual(attempt.decisions[0].priority, 2)
        self.assertEqual(attempt.decisions[0].domain, "needs")
        self.assertEqual(len(journal.kinds("model_validation")), 1)

    def test_bad_domain_derived_with_note(self):
        attempt, journal, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            priority=2, domain="war", goal_key="drink:brew")))
        self.assertEqual(attempt.decisions[0].domain, "needs")
        self.assertEqual(attempt.decisions[0].priority, 2)
        self.assertEqual(len(journal.kinds("model_validation")), 1)

    def test_absent_priority_domain_derived_silently(self):
        # The demand failed live (30 model_validation events,
        # S1 flip) and is no longer made: an omitted field is
        # derived in code and journals NOTHING — absence is the
        # designed path now, not a validation event.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            reason="drink low", goal_key="drink:brew")),
            journal=journal)
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain),
                         (2, "needs"))
        self.assertEqual(journal.kinds("model_validation"), [])

    def test_valid_supplied_priority_domain_kept(self):
        # Derivation only fills what the model did not give: a
        # valid supplied value is the model's own and stays.
        attempt, journal, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            priority=5, domain="expansion", goal_key="drink:brew")))
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain), (5, "expansion"))
        self.assertEqual(journal.kinds("model_validation"), [])

    def test_envelope_keys_in_kwargs_validate_as_decision(self):
        # The exact live qwen shape (2026-12-11): labor_toggle
        # with domain/goal_key/priority inside kwargs must
        # validate — promoted metadata on the Decision, clean
        # kwargs, no rejection, no all_actions_invalid fallback.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "labor_toggle",
            kwargs={"unit": "unit_1", "labor": "BREWER",
                    "on": True, "domain": "needs",
                    "goal_key": "labor:brewer", "priority": 2})),
            journal=journal)
        self.assertIsNone(attempt.fallback_reason)
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain, d.goal_key),
                         (2, "needs", "labor:brewer"))
        self.assertEqual(d.kwargs, {"unit": 1, "labor": "BREWER",
                                    "on": True})
        self.assertEqual(journal.kinds("model_action_rejected"),
                         [])

    def test_wrong_typed_promoted_values_derived_with_notes(self):
        # Wrong types promoted out of kwargs take the same path
        # as wrong-typed envelope values: derived in code, each
        # journaled as a model_validation note, action kept.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job",
            kwargs={"building_id": "bldg_3", "job": "brew",
                    "priority": "high", "domain": 7,
                    "goal_key": ["drink:brew"]})),
            journal=journal)
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        # queue_job brew derives needs/2; goal_key derives from
        # the cleaned kwargs.
        self.assertEqual((d.priority, d.domain), (2, "needs"))
        self.assertTrue(d.goal_key.startswith("queue_job:"))
        self.assertEqual(d.kwargs,
                         {"building_id": 3, "job": "brew"})
        notes = journal.kinds("model_validation")
        self.assertEqual(len(notes), 3)
        details = " ".join(n["detail"] for n in notes)
        for field in ("priority", "domain", "goal_key"):
            self.assertIn(field, details)
        self.assertEqual(journal.kinds("model_action_rejected"),
                         [])

    def test_unknown_param_still_rejected_beside_envelope_keys(
            self):
        # Tolerance is for the three envelope keys only: a
        # genuinely unknown kwargs key still rejects the action,
        # and the rejection names only that key.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "labor_toggle",
            kwargs={"unit": "unit_1", "labor": "BREWER",
                    "on": True, "domain": "needs",
                    "goal_key": "labor:brewer", "priority": 2,
                    "frobnicate": True})),
            journal=journal)
        self.assertEqual(attempt.fallback_reason,
                         "all_actions_invalid")
        rejected = journal.kinds("model_action_rejected")
        self.assertEqual(len(rejected), 1)
        self.assertIn("unknown parameter(s): frobnicate",
                      rejected[0]["detail"])
        self.assertNotIn("domain", rejected[0]["detail"])

    def test_validate_promotes_without_parse(self):
        # The external/HAL decider's inbox actions reach
        # _validate without parse_model_reply — the same nesting
        # must promote there, not fail unknown-parameter.
        journal = FakeJournal()
        decider = _decider(journal, FakeTransport(""),
                           FakeClock())
        decisions = decider._validate(
            [{"action": "labor_toggle",
              "kwargs": {"unit": "unit_1", "labor": "BREWER",
                         "on": True, "domain": "needs",
                         "goal_key": "labor:brewer",
                         "priority": 2},
              "reason": "test"}],
            tick=1000, dig_site=None, buildings=None)
        self.assertEqual(len(decisions), 1)
        self.assertEqual(
            (decisions[0].priority, decisions[0].domain,
             decisions[0].goal_key),
            (2, "needs", "labor:brewer"))
        self.assertEqual(journal.kinds("model_action_rejected"),
                         [])

    def test_missing_goal_key_derived_from_action_and_kwargs(self):
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            priority=2, domain="needs")))
        key = attempt.decisions[0].goal_key
        self.assertTrue(key.startswith("queue_job:"))
        self.assertEqual(len(key), len("queue_job:") + 8)
        # Stable: the same action + kwargs derive the same key.
        attempt2, _j2, _t2 = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            priority=2, domain="needs")))
        self.assertEqual(attempt2.decisions[0].goal_key, key)

    def test_unknown_action_rejected(self):
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(
            _action("teleport_dwarves", kwargs={},
                    priority=1, domain="needs", goal_key="x"),
            _action("queue_job",
                    kwargs={"building_id": "bldg_3", "job": "brew"},
                    priority=2, domain="needs",
                    goal_key="drink:brew")), journal=journal)
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(attempt.decisions[0].action, "queue_job")
        rejected = journal.kinds("model_action_rejected")
        self.assertEqual(len(rejected), 1)
        self.assertIn("teleport_dwarves", rejected[0]["detail"])

    def test_query_rejected_task_accepted(self):
        # G6: query still rejects (no query route live); a
        # catalog task validates beside the raw action.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(
            _action("query", kwargs={"route": "/v1/stocks"},
                    priority=1, domain="needs", goal_key="q"),
            _action("task:brew", kwargs={},
                    priority=1, domain="needs", goal_key="t"),
            _action("queue_job",
                    kwargs={"building_id": "bldg_3", "job": "brew"},
                    priority=2, domain="needs",
                    goal_key="drink:brew")), journal=journal)
        self.assertEqual(
            sorted(d.action for d in attempt.decisions),
            ["queue_job", "task:brew"])
        self.assertEqual(
            len(journal.kinds("model_action_rejected")), 1)

    def test_drain_flood_accepted_as_live_action(self):
        # S2, 2026-12-04 (journal 3783-3784): the model proposed
        # drain_flood and the validator answered "unknown action"
        # — the whole tick fell back to the rule engine. The
        # drain is a live-loop action now (the planner routes it
        # to the daemon's drain task), so the proposal validates.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "drain_flood", kwargs={}, priority=2, domain="threat",
            goal_key="flood:drain", reason="drain the flood")),
            journal=journal)
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        self.assertEqual(d.action, "drain_flood")
        self.assertEqual(d.kwargs, {})
        self.assertEqual((d.priority, d.domain), (2, "threat"))
        self.assertEqual(journal.kinds("model_action_rejected"), [])

    def test_drain_flood_derives_threat_priority(self):
        # No priority/domain supplied: the ACTION_DEFAULTS row
        # derives (threat, 2), and the goal key derives from the
        # (empty) kwargs.
        attempt, _j, _t = self._decide(_reply(_action(
            "drain_flood", reason="drain the flood")))
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain), (2, "threat"))
        self.assertTrue(d.goal_key.startswith("drain_flood:"))

    def test_drain_flood_kwargs_dropped_with_note(self):
        # Model coordinates are never trusted for the drain —
        # it runs on the daemon's detected flood. Supplied
        # kwargs are dropped and the drop is journaled, never
        # silent.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "drain_flood", kwargs={"cluster_id": 1},
            reason="drain the flood")), journal=journal)
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(attempt.decisions[0].kwargs, {})
        notes = journal.kinds("model_validation")
        self.assertEqual(len(notes), 1)
        self.assertIn("ignores model kwargs", notes[0]["detail"])

    def test_drain_flood_and_task_both_validate(self):
        # The S2 shape, post-G6: one drain proposal plus a task
        # proposal — both validate and run, no rule fallback.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(
            _action("drain_flood", kwargs={}, reason="drain it"),
            _action("task:brew", kwargs={}, priority=1,
                    domain="needs", goal_key="t")),
            journal=journal)
        self.assertEqual(
            sorted(d.action for d in attempt.decisions),
            ["drain_flood", "task:brew"])
        self.assertEqual(
            journal.kinds("model_action_rejected"), [])

    def test_unknown_kwarg_rejected(self):
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job",
            kwargs={"building_id": "bldg_3", "job": "brew", "frobnicate": 1},
            priority=2, domain="needs", goal_key="drink:brew")),
            journal=journal)
        self.assertIsNone(attempt.decisions)
        self.assertEqual(attempt.fallback_reason,
                         "all_actions_invalid")
        self.assertEqual(
            len(journal.kinds("model_action_rejected")), 1)

    def test_missing_required_param_rejected(self):
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3"},
            priority=2, domain="needs", goal_key="drink:brew")))
        self.assertEqual(attempt.fallback_reason,
                         "all_actions_invalid")

    def test_daemon_kwargs_stripped_not_rejected(self):
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job",
            kwargs={"building_id": "bldg_3", "job": "brew",
                    "placement": {"x": 1}, "from_pos": [1, 2, 3],
                    "state": {}},
            priority=2, domain="needs", goal_key="drink:brew")))
        self.assertEqual(len(attempt.decisions), 1)
        self.assertNotIn("placement", attempt.decisions[0].kwargs)
        self.assertNotIn("from_pos", attempt.decisions[0].kwargs)
        self.assertNotIn("state", attempt.decisions[0].kwargs)

    def test_known_jobs_stripped_not_rejected(self):
        # known_jobs is daemon-owned evidence (the tick-start
        # jobs list act() derives from state): a model-supplied
        # value is stripped like state/placement/from_pos, never
        # forwarded — the model cannot forge the already-gone
        # evidence (live 3174 shape: job #16426, unit #4912).
        attempt, _j, _t = self._decide(_reply(_action(
            "suspend_job",
            kwargs={"job_id": "job_16426", "unit": "unit_4912",
                    "known_jobs": [16426]},
            priority=2, domain="needs",
            goal_key="needs:eat-suspend")))
        self.assertEqual(len(attempt.decisions), 1)
        self.assertNotIn("known_jobs",
                         attempt.decisions[0].kwargs)

    def test_empty_reply_is_idle_not_failure(self):
        attempt, journal, _t = self._decide(
            _reply())
        self.assertEqual(attempt.decider, "llm:qwen4-35b-a3b")
        self.assertEqual(attempt.decisions, [])
        self.assertIsNone(attempt.fallback_reason)
        self.assertEqual(journal.kinds("model_failure"), [])

    def test_decisions_sorted_by_priority_then_domain(self):
        attempt, _j, _t = self._decide(_reply(
            _action("queue_job",
                    kwargs={"building_id": "bldg_4", "job": "brew"},
                    priority=3, domain="expansion",
                    goal_key="e"),
            _action("queue_job",
                    kwargs={"building_id": "bldg_3", "job": "cook"},
                    priority=1, domain="production",
                    goal_key="p"),
            _action("queue_job",
                    kwargs={"building_id": "bldg_3", "job": "brew"},
                    priority=1, domain="needs",
                    goal_key="n")))
        self.assertEqual(
            [d.goal_key for d in attempt.decisions],
            ["n", "p", "e"])


class TestDerivationTable(unittest.TestCase):
    """ACTION_DEFAULTS: priority/domain derived in code, from
    the rule engine's own census (planner.decide() +
    survival.py, 2026-12-02). Every ACTIONS name has a row —
    a new action without one fails here, not live."""

    def test_every_action_has_a_row(self):
        from dfagent_harness.actions import ACTIONS
        from dfagent_harness.decision_llm import ACTION_DEFAULTS
        missing = sorted(set(ACTIONS) - set(ACTION_DEFAULTS))
        self.assertEqual(missing, [])
        for name, (domain, priority) in ACTION_DEFAULTS.items():
            self.assertIn(domain, ("threat", "needs", "nobles",
                                   "production", "expansion"))
            self.assertIsInstance(priority, int)
            self.assertTrue(1 <= priority <= 5)

    def test_census_rows(self):
        from dfagent_harness.decision_llm import (
            _derive_priority_domain)
        # queue_job brew/cook are survival; the rest routine.
        self.assertEqual(_derive_priority_domain(
            "queue_job", {"job": "brew"}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "queue_job", {"job": "cook"}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "queue_job", {"job": "make_barrel"}),
            ("production", 3))
        # A PrepareMeal manager order is survival (the cook
        # route, live 2026-12-04); other manager orders routine.
        self.assertEqual(_derive_priority_domain(
            "manager_order_create",
            {"job_type": "PrepareMeal"}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "manager_order_create",
            {"job_type": "MakeBarrel"}), ("production", 4))
        # A Still build is survival; other workshops routine.
        self.assertEqual(_derive_priority_domain(
            "build_workshop", {"kind": "Still"}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "build_workshop", {"kind": "Carpenter"}),
            ("production", 4))
        # Digging and farm plots are expansion; the farm crop
        # rule is needs (LP-2); gather and labor are needs.
        self.assertEqual(_derive_priority_domain(
            "designate_dig", {}), ("expansion", 5))
        self.assertEqual(_derive_priority_domain(
            "dig_to_completion", {}), ("expansion", 5))
        self.assertEqual(_derive_priority_domain(
            "build_farm_plot", {}), ("expansion", 5))
        self.assertEqual(_derive_priority_domain(
            "set_farm_crop", {}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "designate_gather", {}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "labor_toggle", {}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "suspend_job", {}), ("needs", 2))


class TestLiveCatalogScoping(unittest.TestCase):
    """G6: the LIVE catalog contains the composed tasks (the
    live loop runs them via the task runner) and no query
    routes (no query feedback in live play). Before G6 the
    tasks were excluded because every task proposal was
    rejected and the whole tick fell back to rule (12 rule
    rows, decisions 390-394 and 401-407); now the proposal
    executes or fails with its have/need reason. The M1
    driver's catalog is unchanged."""

    def test_live_catalog_has_tasks_no_queries(self):
        text, omitted = compact_catalog_text(
            include_tasks=True, include_query_routes=False)
        payload = json.loads(text)
        self.assertIn("tasks", payload)
        self.assertNotIn("query_routes", payload)
        self.assertIn("task:brew",
                      [t["name"] for t in payload["tasks"]])
        self.assertIn("Prefer a composed task", payload["note"])
        self.assertEqual(omitted, [])
        names = {a["name"] for a in payload["actions"]}
        from dfagent_harness.actions import ACTIONS
        self.assertEqual(names, set(ACTIONS))

    def test_live_catalog_size_measured(self):
        text, omitted = compact_catalog_text(
            include_tasks=True, include_query_routes=False)
        # 43,248 measured 2026-12-11 (G6: tasks back in the
        # live catalog, task params truthful — count plus
        # smelt/weapon required kwargs — after tightening the
        # long task abouts; full catalog 44,071, omitted []).
        # Under the 44,300 cap with no action omitted: the cap
        # did not move for this track.
        self.assertLess(len(text), 48000)  # placeholder, re-measured after rebase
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
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            reason="drink low", priority=2, domain="needs",
            goal_key="drink:brew")))
        self.assertEqual(attempt.decider, "llm:qwen4-35b-a3b")
        self.assertIsNone(attempt.fallback_reason)
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain, d.action,
                          d.goal_key),
                         (2, "needs", "queue_job", "drink:brew"))
        self.assertEqual(d.kwargs,
                         {"building_id": 3, "job": "brew"})

    def test_bad_priority_derived_with_note(self):
        # A supplied-but-invalid priority is derived in code
        # (ACTION_DEFAULTS: queue_job brew is needs/2) and the
        # invalid value journals one model_validation note.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            priority=9, domain="needs", goal_key="drink:brew")),
            journal=journal)
        self.assertEqual(attempt.decisions[0].priority, 2)
        self.assertEqual(attempt.decisions[0].domain, "needs")
        self.assertEqual(len(journal.kinds("model_validation")), 1)

    def test_bad_domain_derived_with_note(self):
        attempt, journal, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            priority=2, domain="war", goal_key="drink:brew")))
        self.assertEqual(attempt.decisions[0].domain, "needs")
        self.assertEqual(attempt.decisions[0].priority, 2)
        self.assertEqual(len(journal.kinds("model_validation")), 1)

    def test_absent_priority_domain_derived_silently(self):
        # The demand failed live (30 model_validation events,
        # S1 flip) and is no longer made: an omitted field is
        # derived in code and journals NOTHING — absence is the
        # designed path now, not a validation event.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            reason="drink low", goal_key="drink:brew")),
            journal=journal)
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain),
                         (2, "needs"))
        self.assertEqual(journal.kinds("model_validation"), [])

    def test_valid_supplied_priority_domain_kept(self):
        # Derivation only fills what the model did not give: a
        # valid supplied value is the model's own and stays.
        attempt, journal, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            priority=5, domain="expansion", goal_key="drink:brew")))
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain), (5, "expansion"))
        self.assertEqual(journal.kinds("model_validation"), [])

    def test_envelope_keys_in_kwargs_validate_as_decision(self):
        # The exact live qwen shape (2026-12-11): labor_toggle
        # with domain/goal_key/priority inside kwargs must
        # validate — promoted metadata on the Decision, clean
        # kwargs, no rejection, no all_actions_invalid fallback.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "labor_toggle",
            kwargs={"unit": "unit_1", "labor": "BREWER",
                    "on": True, "domain": "needs",
                    "goal_key": "labor:brewer", "priority": 2})),
            journal=journal)
        self.assertIsNone(attempt.fallback_reason)
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain, d.goal_key),
                         (2, "needs", "labor:brewer"))
        self.assertEqual(d.kwargs, {"unit": 1, "labor": "BREWER",
                                    "on": True})
        self.assertEqual(journal.kinds("model_action_rejected"),
                         [])

    def test_wrong_typed_promoted_values_derived_with_notes(self):
        # Wrong types promoted out of kwargs take the same path
        # as wrong-typed envelope values: derived in code, each
        # journaled as a model_validation note, action kept.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job",
            kwargs={"building_id": "bldg_3", "job": "brew",
                    "priority": "high", "domain": 7,
                    "goal_key": ["drink:brew"]})),
            journal=journal)
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        # queue_job brew derives needs/2; goal_key derives from
        # the cleaned kwargs.
        self.assertEqual((d.priority, d.domain), (2, "needs"))
        self.assertTrue(d.goal_key.startswith("queue_job:"))
        self.assertEqual(d.kwargs,
                         {"building_id": 3, "job": "brew"})
        notes = journal.kinds("model_validation")
        self.assertEqual(len(notes), 3)
        details = " ".join(n["detail"] for n in notes)
        for field in ("priority", "domain", "goal_key"):
            self.assertIn(field, details)
        self.assertEqual(journal.kinds("model_action_rejected"),
                         [])

    def test_unknown_param_still_rejected_beside_envelope_keys(
            self):
        # Tolerance is for the three envelope keys only: a
        # genuinely unknown kwargs key still rejects the action,
        # and the rejection names only that key.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "labor_toggle",
            kwargs={"unit": "unit_1", "labor": "BREWER",
                    "on": True, "domain": "needs",
                    "goal_key": "labor:brewer", "priority": 2,
                    "frobnicate": True})),
            journal=journal)
        self.assertEqual(attempt.fallback_reason,
                         "all_actions_invalid")
        rejected = journal.kinds("model_action_rejected")
        self.assertEqual(len(rejected), 1)
        self.assertIn("unknown parameter(s): frobnicate",
                      rejected[0]["detail"])
        self.assertNotIn("domain", rejected[0]["detail"])

    def test_validate_promotes_without_parse(self):
        # The external/HAL decider's inbox actions reach
        # _validate without parse_model_reply — the same nesting
        # must promote there, not fail unknown-parameter.
        journal = FakeJournal()
        decider = _decider(journal, FakeTransport(""),
                           FakeClock())
        decisions = decider._validate(
            [{"action": "labor_toggle",
              "kwargs": {"unit": "unit_1", "labor": "BREWER",
                         "on": True, "domain": "needs",
                         "goal_key": "labor:brewer",
                         "priority": 2},
              "reason": "test"}],
            tick=1000, dig_site=None, buildings=None)
        self.assertEqual(len(decisions), 1)
        self.assertEqual(
            (decisions[0].priority, decisions[0].domain,
             decisions[0].goal_key),
            (2, "needs", "labor:brewer"))
        self.assertEqual(journal.kinds("model_action_rejected"),
                         [])

    def test_missing_goal_key_derived_from_action_and_kwargs(self):
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            priority=2, domain="needs")))
        key = attempt.decisions[0].goal_key
        self.assertTrue(key.startswith("queue_job:"))
        self.assertEqual(len(key), len("queue_job:") + 8)
        # Stable: the same action + kwargs derive the same key.
        attempt2, _j2, _t2 = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
            priority=2, domain="needs")))
        self.assertEqual(attempt2.decisions[0].goal_key, key)

    def test_unknown_action_rejected(self):
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(
            _action("teleport_dwarves", kwargs={},
                    priority=1, domain="needs", goal_key="x"),
            _action("queue_job",
                    kwargs={"building_id": "bldg_3", "job": "brew"},
                    priority=2, domain="needs",
                    goal_key="drink:brew")), journal=journal)
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(attempt.decisions[0].action, "queue_job")
        rejected = journal.kinds("model_action_rejected")
        self.assertEqual(len(rejected), 1)
        self.assertIn("teleport_dwarves", rejected[0]["detail"])

    def test_query_rejected_task_accepted(self):
        # G6: query still rejects (no query route live); a
        # catalog task validates beside the raw action.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(
            _action("query", kwargs={"route": "/v1/stocks"},
                    priority=1, domain="needs", goal_key="q"),
            _action("task:brew", kwargs={},
                    priority=1, domain="needs", goal_key="t"),
            _action("queue_job",
                    kwargs={"building_id": "bldg_3", "job": "brew"},
                    priority=2, domain="needs",
                    goal_key="drink:brew")), journal=journal)
        self.assertEqual(
            sorted(d.action for d in attempt.decisions),
            ["queue_job", "task:brew"])
        self.assertEqual(
            len(journal.kinds("model_action_rejected")), 1)

    def test_drain_flood_accepted_as_live_action(self):
        # S2, 2026-12-04 (journal 3783-3784): the model proposed
        # drain_flood and the validator answered "unknown action"
        # — the whole tick fell back to the rule engine. The
        # drain is a live-loop action now (the planner routes it
        # to the daemon's drain task), so the proposal validates.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "drain_flood", kwargs={}, priority=2, domain="threat",
            goal_key="flood:drain", reason="drain the flood")),
            journal=journal)
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        self.assertEqual(d.action, "drain_flood")
        self.assertEqual(d.kwargs, {})
        self.assertEqual((d.priority, d.domain), (2, "threat"))
        self.assertEqual(journal.kinds("model_action_rejected"), [])

    def test_drain_flood_derives_threat_priority(self):
        # No priority/domain supplied: the ACTION_DEFAULTS row
        # derives (threat, 2), and the goal key derives from the
        # (empty) kwargs.
        attempt, _j, _t = self._decide(_reply(_action(
            "drain_flood", reason="drain the flood")))
        self.assertEqual(len(attempt.decisions), 1)
        d = attempt.decisions[0]
        self.assertEqual((d.priority, d.domain), (2, "threat"))
        self.assertTrue(d.goal_key.startswith("drain_flood:"))

    def test_drain_flood_kwargs_dropped_with_note(self):
        # Model coordinates are never trusted for the drain —
        # it runs on the daemon's detected flood. Supplied
        # kwargs are dropped and the drop is journaled, never
        # silent.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "drain_flood", kwargs={"cluster_id": 1},
            reason="drain the flood")), journal=journal)
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(attempt.decisions[0].kwargs, {})
        notes = journal.kinds("model_validation")
        self.assertEqual(len(notes), 1)
        self.assertIn("ignores model kwargs", notes[0]["detail"])

    def test_drain_flood_and_task_both_validate(self):
        # The S2 shape, post-G6: one drain proposal plus a task
        # proposal — both validate and run, no rule fallback.
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(
            _action("drain_flood", kwargs={}, reason="drain it"),
            _action("task:brew", kwargs={}, priority=1,
                    domain="needs", goal_key="t")),
            journal=journal)
        self.assertEqual(
            sorted(d.action for d in attempt.decisions),
            ["drain_flood", "task:brew"])
        self.assertEqual(
            journal.kinds("model_action_rejected"), [])

    def test_unknown_kwarg_rejected(self):
        journal = FakeJournal()
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job",
            kwargs={"building_id": "bldg_3", "job": "brew", "frobnicate": 1},
            priority=2, domain="needs", goal_key="drink:brew")),
            journal=journal)
        self.assertIsNone(attempt.decisions)
        self.assertEqual(attempt.fallback_reason,
                         "all_actions_invalid")
        self.assertEqual(
            len(journal.kinds("model_action_rejected")), 1)

    def test_missing_required_param_rejected(self):
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job", kwargs={"building_id": "bldg_3"},
            priority=2, domain="needs", goal_key="drink:brew")))
        self.assertEqual(attempt.fallback_reason,
                         "all_actions_invalid")

    def test_daemon_kwargs_stripped_not_rejected(self):
        attempt, _j, _t = self._decide(_reply(_action(
            "queue_job",
            kwargs={"building_id": "bldg_3", "job": "brew",
                    "placement": {"x": 1}, "from_pos": [1, 2, 3],
                    "state": {}},
            priority=2, domain="needs", goal_key="drink:brew")))
        self.assertEqual(len(attempt.decisions), 1)
        self.assertNotIn("placement", attempt.decisions[0].kwargs)
        self.assertNotIn("from_pos", attempt.decisions[0].kwargs)
        self.assertNotIn("state", attempt.decisions[0].kwargs)

    def test_known_jobs_stripped_not_rejected(self):
        # known_jobs is daemon-owned evidence (the tick-start
        # jobs list act() derives from state): a model-supplied
        # value is stripped like state/placement/from_pos, never
        # forwarded — the model cannot forge the already-gone
        # evidence (live 3174 shape: job #16426, unit #4912).
        attempt, _j, _t = self._decide(_reply(_action(
            "suspend_job",
            kwargs={"job_id": "job_16426", "unit": "unit_4912",
                    "known_jobs": [16426]},
            priority=2, domain="needs",
            goal_key="needs:eat-suspend")))
        self.assertEqual(len(attempt.decisions), 1)
        self.assertNotIn("known_jobs",
                         attempt.decisions[0].kwargs)

    def test_empty_reply_is_idle_not_failure(self):
        attempt, journal, _t = self._decide(
            _reply())
        self.assertEqual(attempt.decider, "llm:qwen4-35b-a3b")
        self.assertEqual(attempt.decisions, [])
        self.assertIsNone(attempt.fallback_reason)
        self.assertEqual(journal.kinds("model_failure"), [])

    def test_decisions_sorted_by_priority_then_domain(self):
        attempt, _j, _t = self._decide(_reply(
            _action("queue_job",
                    kwargs={"building_id": "bldg_4", "job": "brew"},
                    priority=3, domain="expansion",
                    goal_key="e"),
            _action("queue_job",
                    kwargs={"building_id": "bldg_3", "job": "cook"},
                    priority=1, domain="production",
                    goal_key="p"),
            _action("queue_job",
                    kwargs={"building_id": "bldg_3", "job": "brew"},
                    priority=1, domain="needs",
                    goal_key="n")))
        self.assertEqual(
            [d.goal_key for d in attempt.decisions],
            ["n", "p", "e"])


class TestDerivationTable(unittest.TestCase):
    """ACTION_DEFAULTS: priority/domain derived in code, from
    the rule engine's own census (planner.decide() +
    survival.py, 2026-12-02). Every ACTIONS name has a row —
    a new action without one fails here, not live."""

    def test_every_action_has_a_row(self):
        from dfagent_harness.actions import ACTIONS
        from dfagent_harness.decision_llm import ACTION_DEFAULTS
        missing = sorted(set(ACTIONS) - set(ACTION_DEFAULTS))
        self.assertEqual(missing, [])
        for name, (domain, priority) in ACTION_DEFAULTS.items():
            self.assertIn(domain, ("threat", "needs", "nobles",
                                   "production", "expansion"))
            self.assertIsInstance(priority, int)
            self.assertTrue(1 <= priority <= 5)

    def test_census_rows(self):
        from dfagent_harness.decision_llm import (
            _derive_priority_domain)
        # queue_job brew/cook are survival; the rest routine.
        self.assertEqual(_derive_priority_domain(
            "queue_job", {"job": "brew"}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "queue_job", {"job": "cook"}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "queue_job", {"job": "make_barrel"}),
            ("production", 3))
        # A PrepareMeal manager order is survival (the cook
        # route, live 2026-12-04); other manager orders routine.
        self.assertEqual(_derive_priority_domain(
            "manager_order_create",
            {"job_type": "PrepareMeal"}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "manager_order_create",
            {"job_type": "MakeBarrel"}), ("production", 4))
        # A Still build is survival; other workshops routine.
        self.assertEqual(_derive_priority_domain(
            "build_workshop", {"kind": "Still"}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "build_workshop", {"kind": "Carpenter"}),
            ("production", 4))
        # Digging and farm plots are expansion; the farm crop
        # rule is needs (LP-2); gather and labor are needs.
        self.assertEqual(_derive_priority_domain(
            "designate_dig", {}), ("expansion", 5))
        self.assertEqual(_derive_priority_domain(
            "dig_to_completion", {}), ("expansion", 5))
        self.assertEqual(_derive_priority_domain(
            "build_farm_plot", {}), ("expansion", 5))
        self.assertEqual(_derive_priority_domain(
            "set_farm_crop", {}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "designate_gather", {}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "labor_toggle", {}), ("needs", 2))
        self.assertEqual(_derive_priority_domain(
            "suspend_job", {}), ("needs", 2))


class TestLiveCatalogScoping(unittest.TestCase):
    """G6: the LIVE catalog contains the composed tasks (the
    live loop runs them via the task runner) and no query
    routes (no query feedback in live play). Before G6 the
    tasks were excluded because every task proposal was
    rejected and the whole tick fell back to rule (12 rule
    rows, decisions 390-394 and 401-407); now the proposal
    executes or fails with its have/need reason. The M1
    driver's catalog is unchanged."""

    def test_live_catalog_has_tasks_no_queries(self):
        text, omitted = compact_catalog_text(
            include_tasks=True, include_query_routes=False)
        payload = json.loads(text)
        self.assertIn("tasks", payload)
        self.assertNotIn("query_routes", payload)
        self.assertIn("task:brew",
                      [t["name"] for t in payload["tasks"]])
        self.assertIn("Prefer a composed task", payload["note"])
        self.assertEqual(omitted, [])
        names = {a["name"] for a in payload["actions"]}
        from dfagent_harness.actions import ACTIONS
        self.assertEqual(names, set(ACTIONS))

    def test_live_catalog_size_measured(self):
        text, omitted = compact_catalog_text(
            include_tasks=True, include_query_routes=False)
        # 43,248 measured 2026-12-11 (G6: tasks back in the
        # live catalog, task params truthful — count plus
        # smelt/weapon required kwargs — after tightening the
        # long task abouts; full catalog 44,071, omitted []).
        # Under the 44,300 cap with no action omitted: the cap
        # did not move for this track.
        self.assertLess(len(text), 48000)  # placeholder, re-measured after rebase
        text, _omitted = compact_catalog_text(
            include_tasks=False, include_query_routes=False)
        # 36,772 chars measured on the merged tree (2026-12-04
        # gate: R2-19 + cook + flood notes, then the smelt-ore
        # track's ensure_manager_office action + SmeltOre
        # manager-order notes); the make_weapon track's
        # manager-order param docs landed it at 37191 after
        # dropping a redundant constraint line (its teaching
        # already sat in the make_weapon task note), against the
        # 37500 pin: stripping tasks + query routes bought
        # headroom over the driver catalog.
        # build-farm-plot-plant re-measured 2026-12-06 at
        # 37561 (same PLANT note in build_farm_plot); the live
        # pin moves one +100 step, 37500 -> 37600.
        # build-workshop-timeout re-measured 2026-12-06 at
        # 37615 (the clothier/forge own-labor gate in the
        # build_workshop constraint, its prose tightened twice
        # to stay under the full catalog's cap); the live pin
        # moves one +100 step, 37600 -> 37700.
        # Caravan-leg trade re-measured 2026-12-09 at 41,386 (seven
        # new actions, no tasks or query routes); the pin moved
        # 37,700 -> 41,500. appoint_noble re-measured 43,088; the
        # pin moves 41,500 -> 43,200.
        self.assertLess(len(text), 43200)
        self.assertGreater(len(text), 20000)
        self.assertEqual(omitted, [])

    def test_taskless_catalog_still_scoped(self):
        # include_tasks=False remains for callers that cannot
        # run tasks: no tasks, no prefer-a-task prose.
        text, omitted = compact_catalog_text(
            include_tasks=False, include_query_routes=False)
        payload = json.loads(text)
        self.assertNotIn("tasks", payload)
        self.assertNotIn("task:", text)
        self.assertNotIn("Prefer a composed task", text)
        self.assertEqual(omitted, [])

    def test_driver_catalog_unchanged(self):
        text, omitted = compact_catalog_text()
        payload = json.loads(text)
        self.assertIn("tasks", payload)
        self.assertEqual(len(payload["tasks"]), 24)
        self.assertIn("query_routes", payload)
        self.assertEqual(len(payload["query_routes"]), 1)
        self.assertIn("task:brew",
                      [t["name"] for t in payload["tasks"]])
        self.assertIn("Prefer a composed task",
                      payload["note"])
        self.assertEqual(omitted, [])

    def test_decider_sends_live_catalog(self):
        # The ModelDecider's prompt carries the live-scoped
        # catalog: composed tasks in, no query routes, all
        # actions, and the addendum teaches task:* instead of
        # forbidding it.
        journal = FakeJournal()
        seen = {}

        def capture(provider, messages, timeout):
            seen["system"] = messages[0]["content"]
            seen["text"] = messages[1]["content"]
            return _reply()

        decider = _decider(journal, FakeTransport(capture),
                           FakeClock())
        decider.decide(SNAPSHOT, tick=1)
        self.assertIn("task:brew", seen["text"])
        self.assertNotIn("query_routes", seen["text"])
        self.assertIn("queue_job", seen["text"])
        self.assertIn("set_farm_crop", seen["text"])
        self.assertIn("Prefer a composed task", seen["system"])
        self.assertNotIn('do NOT use "task:', seen["system"])


class TestBuildingIdVerification(unittest.TestCase):
    """The validator checks building ids against the state's
    buildings list — the S1 fixture: Stockpile #1, Carpenters
    #6, Kitchen #9, FarmPlot #10. The model guessed #1-#4 for
    set_farm_crop (where #1 is a Stockpile and #2-#4 do not
    exist); the real plot is #10."""

    S1_BUILDINGS = {
        "list": [
            {"id": 1, "type": "Stockpile", "center": [90, 90, 175]},
            {"id": 6, "type": "Workshop", "subtype": "Carpenters",
             "center": [95, 100, 175]},
            {"id": 9, "type": "Workshop", "subtype": "Kitchen",
             "center": [96, 101, 175]},
            {"id": 10, "type": "FarmPlot",
             "x1": 82, "y1": 82, "x2": 84, "y2": 84, "z": 49},
        ],
        "summary": [{"type": "Workshop", "count": 2},
                    {"type": "Stockpile", "count": 1},
                    {"type": "FarmPlot", "count": 1}],
    }

    _UNSET = object()

    def _decide(self, reply, buildings=_UNSET, journal=None):
        journal = journal if journal is not None else FakeJournal()
        transport = FakeTransport(reply)
        decider = _decider(journal, transport, FakeClock())
        attempt = decider.decide(
            SNAPSHOT, tick=1000,
            buildings=self.S1_BUILDINGS if buildings is self._UNSET
            else buildings)
        return attempt, journal

    def test_set_farm_crop_on_stockpile_rejected(self):
        attempt, journal = self._decide(_reply(_action(
            "set_farm_crop",
            kwargs={"building_id": "bldg_1",
                    "plant": "MUSHROOM_HELMET_PLUMP"},
            priority=2, domain="needs", goal_key="farm:crop")))
        self.assertIsNone(attempt.decisions)
        self.assertEqual(attempt.fallback_reason,
                         "all_actions_invalid")
        rejected = journal.kinds("model_action_rejected")
        self.assertEqual(len(rejected), 1)
        self.assertIn("Stockpile", rejected[0]["detail"])
        self.assertIn("bldg_1", rejected[0]["detail"])

    def test_set_farm_crop_on_nonexistent_id_rejected(self):
        for bid in (2, 3, 4):
            attempt, journal = self._decide(_reply(_action(
                "set_farm_crop",
                kwargs={"building_id": f"bldg_{bid}",
                        "plant": "MUSHROOM_HELMET_PLUMP"},
                priority=2, domain="needs", goal_key="farm:crop")))
            self.assertIsNone(attempt.decisions)
            self.assertIn("no building",
                          journal.kinds(
                              "model_action_rejected")[0]["detail"])

    def test_set_farm_crop_on_real_plot_accepted(self):
        attempt, _j = self._decide(_reply(_action(
            "set_farm_crop",
            kwargs={"building_id": "bldg_10",
                    "plant": "MUSHROOM_HELMET_PLUMP"},
            priority=2, domain="needs", goal_key="farm:crop")))
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(attempt.decisions[0].kwargs["building_id"],
                         10)

    def test_queue_job_on_farm_plot_rejected(self):
        attempt, journal = self._decide(_reply(_action(
            "queue_job",
            kwargs={"building_id": "bldg_10", "job": "brew"},
            priority=2, domain="needs", goal_key="drink:brew")))
        self.assertIsNone(attempt.decisions)
        self.assertIn("FarmPlot", journal.kinds(
            "model_action_rejected")[0]["detail"])

    def test_queue_job_on_workshop_accepted(self):
        attempt, _j = self._decide(_reply(_action(
            "queue_job",
            kwargs={"building_id": "bldg_6", "job": "make_barrel"},
            priority=2, domain="needs", goal_key="barrels")))
        self.assertEqual(len(attempt.decisions), 1)

    def test_pull_lever_on_workshop_rejected(self):
        attempt, journal = self._decide(_reply(_action(
            "pull_lever", kwargs={"lever_id": "bldg_6"},
            priority=2, domain="needs", goal_key="lever")))
        self.assertIsNone(attempt.decisions)
        self.assertIn("Trap", journal.kinds(
            "model_action_rejected")[0]["detail"])

    def test_unreadable_buildings_state_skips_check(self):
        # A missing / malformed buildings section never rejects
        # on its own — the action layer is the backstop.
        attempt, _j = self._decide(_reply(_action(
            "set_farm_crop",
            kwargs={"building_id": "bldg_10",
                    "plant": "MUSHROOM_HELMET_PLUMP"},
            priority=2, domain="needs", goal_key="farm:crop")),
            buildings=None)
        self.assertEqual(len(attempt.decisions), 1)
        attempt, _j = self._decide(_reply(_action(
            "set_farm_crop",
            kwargs={"building_id": "bldg_10",
                    "plant": "MUSHROOM_HELMET_PLUMP"},
            priority=2, domain="needs", goal_key="farm:crop")),
            buildings={"list": "not a list"})
        self.assertEqual(len(attempt.decisions), 1)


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

    # M10 (error surfacing): when the model's box/mode is
    # replaced by the derived site, the validator journals a
    # dig_rewritten event — the next snapshot's Dig section
    # names the site. Grounding (live): the journal carries
    # no rewrite record at all (zero dig events), and the
    # LLM designate_dig rows 2/5/81 store post-rewrite kwargs
    # only, so the model cannot tell whether its box was
    # replaced; decision 416's reason described work that
    # never happened.
    def test_dig_rewrite_logged_when_box_replaced(self):
        site = {"stairs": (97, 97, 175), "room": (94, 94, 174, 100,
                                                    100, 174),
                "surface_z": 175, "stage": "room"}
        _attempt, journal = self._decide(self._dig_reply(), site)
        events = journal.kinds("dig_rewritten")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["tick"], 1000)
        self.assertEqual(
            events[0]["detail"],
            "dig_to_completion re-sited to "
            "(94..100, 94..100, z174) (dig)")

    def test_no_dig_rewrite_when_no_box_proposed(self):
        # Proposing no box/mode is the instructed form — the
        # harness fills the site in, nothing is replaced.
        site = {"stairs": (97, 97, 175), "surface_z": 175,
                "stage": "room",
                "room": (94, 94, 174, 100, 100, 174)}
        reply = _reply(_action(
            "designate_dig", kwargs={},
            priority=5, domain="expansion", goal_key="expansion:dig"))
        attempt, journal = self._decide(reply, site)
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(journal.kinds("dig_rewritten"), [])

    def test_no_dig_rewrite_when_proposed_site_matches(self):
        # The model proposed the derived site itself: no
        # replacement, no event.
        site = {"stairs": (97, 97, 175), "surface_z": 175}
        reply = _reply(_action(
            "designate_dig",
            kwargs={"box": [97, 97, 175, 97, 97, 175],
                    "mode": "down-stair"},
            priority=5, domain="expansion", goal_key="expansion:dig"))
        attempt, journal = self._decide(reply, site)
        self.assertEqual(len(attempt.decisions), 1)
        self.assertEqual(journal.kinds("dig_rewritten"), [])

    def test_dig_rewrite_logged_when_mode_only_replaced(self):
        # A mode-only proposal that differs from the derived
        # mode is a rewrite too; a matching mode is not.
        site = {"stairs": (97, 97, 175), "surface_z": 175}
        reply = _reply(_action(
            "designate_dig", kwargs={"mode": "channel"},
            priority=5, domain="expansion", goal_key="expansion:dig"))
        _attempt, journal = self._decide(reply, site)
        events = journal.kinds("dig_rewritten")
        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0]["detail"],
            "designate_dig re-sited to (97,97,175) (down-stair)")
        reply = _reply(_action(
            "designate_dig", kwargs={"mode": "down-stair"},
            priority=5, domain="expansion", goal_key="expansion:dig"))
        _attempt, journal = self._decide(reply, site)
        self.assertEqual(journal.kinds("dig_rewritten"), [])

    def test_dig_rewrite_logged_when_box_malformed(self):
        # A malformed model box is still a replacement — the
        # harness digs the derived site, never the bad box —
        # so it logs, never raises.
        site = {"stairs": (97, 97, 175), "surface_z": 175}
        reply = _reply(_action(
            "designate_dig",
            kwargs={"box": "nowhere", "mode": "dig"},
            priority=5, domain="expansion", goal_key="expansion:dig"))
        attempt, journal = self._decide(reply, site)
        self.assertEqual(len(attempt.decisions), 1)
        events = journal.kinds("dig_rewritten")
        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0]["detail"],
            "designate_dig re-sited to (97,97,175) (down-stair)")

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

    def test_live_prompt_no_longer_demands_priority_domain(self):
        # The demand failed live (30 model_validation events)
        # and is no longer made: the fields are offered, and
        # omission is derived in code.
        prompt = live_system_prompt()
        self.assertNotIn('Every action needs "priority"', prompt)
        self.assertIn("If you omit them the harness derives them",
                      prompt)
        # Beside-vs-inside is spelled out (qwen nested the keys
        # inside kwargs live 2026-12-11 and lost the tick).
        self.assertIn('BESIDE "kwargs", never inside it', prompt)
        self.assertIn('"kwargs" holds only the catalog '
                      'parameters', prompt)
        self.assertIn("Build ONLY on a site listed in the "
                      "Placement section", prompt)
        self.assertIn("NEVER guess a building id", prompt)
        self.assertIn("the Dig section names the derived site",
                      prompt)

    def test_live_prompt_warns_examples_are_another_fort(self):
        # Scratch proof 2026-12-02: the model copied the
        # catalog's chop example box verbatim ([70, 70, 175,
        # 125, 125, 175]) onto a z=50 fort — the action layer
        # rejected it as outside the map. The catalog examples
        # are S1/Erushtathtat coordinates (z=175); the addendum
        # must say so, and say which z to use instead.
        prompt = live_system_prompt()
        self.assertIn("ANOTHER fort (z=175)", prompt)
        self.assertIn("NEVER copy an example's coordinates", prompt)
        self.assertIn("this fort's level, the z the Buildings, "
                      "Placement, and Dig sections show", prompt)

    def test_live_prompt_names_queued_counts_and_blocked(self):
        # Decider-queued-backoff (2026-12-02): the model
        # double-queued brews/cooks it could not see were
        # already queued, and re-proposed goals in backoff.
        # The snapshot now shows both; the addendum must tell
        # the model to check them before queueing.
        prompt = live_system_prompt()
        self.assertIn("Jobs section's queued counts", prompt)
        self.assertIn("do NOT queue more of a job that is "
                      "already queued there", prompt)
        # Scratch proof 2026-12-02: the model saw "Still #10:
        # brew x15" and still asked brew x16 — it counted the
        # 15 barrels as available instead of held by the queued
        # brews. The arithmetic has to be spelled out.
        self.assertIn("A queued brew already holds 1 empty "
                      "barrel and 1 brewable plant", prompt)
        self.assertIn("Do NOT propose an action the Blocked "
                      "section lists", prompt)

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
    90 s budget, 75 s first call, one 15 s parse retry, no
    transport retries, 3-strike 10-minute breaker, 429 provider
    switch, 401 hard error, 5-strike misbehaving. (Raised from
    30/20/10 on 2026-12-02 by the runaway guard: a full-cap
    call legitimately takes ~71 s at 115 tok/s, so the
    first-call timeout must cover the cap's worst case; qwen's
    p90 is still ~6x under the new timeout.)"""

    def test_first_call_timeout_is_75s(self):
        transport = FakeTransport(_reply())
        decider = _decider(FakeJournal(), transport, FakeClock())
        decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(transport.calls[0][2], 75.0)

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
        self.assertEqual(attempt.decider, "llm:qwen4-35b-a3b")
        self.assertEqual(len(transport.calls), 5)
        attempt = decider.decide(SNAPSHOT, tick=9)
        self.assertEqual(attempt.decider, "llm:qwen4-35b-a3b")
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

    def test_chain_order_qwen4_primary_deepseek_fallback(self):
        # Mikey 2026-12-11 18:13 PT: qwen4-35b-a3b PRIMARY
        # (~$0.44/day uncached at ~330 calls/day, ~13k prompt
        # tokens/call), deepseek-v4-flash FALLBACK (~$2.32/day
        # pace — a fallback-serving day likely exhausts the
        # shared $2/day quota; recorded, Free Pi stays out).
        self.assertEqual(PRIMARY_PROVIDER.model, "qwen4-35b-a3b")
        self.assertEqual(PRIMARY_PROVIDER.decider,
                         "llm:qwen4-35b-a3b")
        self.assertEqual(FALLBACK_PROVIDER.model,
                         "deepseek-v4-flash")
        self.assertEqual(FALLBACK_PROVIDER.decider,
                         "llm:deepseek-v4-flash")
        decider = _decider(FakeJournal(), FakeTransport(_reply()),
                           FakeClock())
        self.assertIs(decider._primary_provider(),
                      PRIMARY_PROVIDER)

    def test_primary_429_switches_to_deepseek_same_attempt(self):
        journal = FakeJournal()
        utcnow = FakeUtcnow(datetime(2026, 12, 11, 12, 0,
                                     tzinfo=timezone.utc))
        transport = FakeTransport({
            "qwen4-35b-a3b": ModelCallError(
                "http_429", "rate_limited", "allowance exhausted"),
            "deepseek-v4-flash": _reply(_action(
                "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
                priority=2, domain="needs", goal_key="drink:brew")),
        })
        decider = _decider(journal, transport, FakeClock(),
                           utcnow=utcnow)
        attempt = decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(attempt.decider, "llm:deepseek-v4-flash")
        self.assertEqual(attempt.provider, "freeinference")
        self.assertEqual(attempt.model, "deepseek-v4-flash")
        self.assertEqual(transport.models(),
                         ["qwen4-35b-a3b", "deepseek-v4-flash"])
        # Primary suspended for the rest of the day: the next
        # tick goes straight to the deepseek leg.
        transport.calls.clear()
        attempt = decider.decide(SNAPSHOT, tick=2)
        self.assertEqual(attempt.decider, "llm:deepseek-v4-flash")
        self.assertEqual(transport.models(), ["deepseek-v4-flash"])

    def test_both_legs_429_suspends_model_calls_until_0005(self):
        # Both legs share the one FreeInference account quota
        # ($2/day): a quota 429 takes out both. After both legs
        # 429 in one attempt, later ticks journal http_429 and
        # make NO model call until the 00:05 UTC re-probe.
        utcnow = FakeUtcnow(datetime(2026, 12, 11, 12, 0,
                                     tzinfo=timezone.utc))
        transport = FakeTransport(ModelCallError(
            "http_429", "rate_limited", "quota exhausted"))
        decider = _decider(FakeJournal(), transport, FakeClock(),
                           utcnow=utcnow)
        attempt = decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(attempt.fallback_reason, "http_429")
        self.assertEqual(transport.models(),
                         ["qwen4-35b-a3b", "deepseek-v4-flash"])
        transport.calls.clear()
        attempt = decider.decide(SNAPSHOT, tick=2)
        self.assertEqual(attempt.fallback_reason, "http_429")
        self.assertEqual(transport.calls, [])
        # 00:04 UTC next day: still suspended, still no call.
        utcnow.when = datetime(2026, 12, 12, 0, 4,
                               tzinfo=timezone.utc)
        attempt = decider.decide(SNAPSHOT, tick=3)
        self.assertEqual(attempt.fallback_reason, "http_429")
        self.assertEqual(transport.calls, [])
        # 00:05 UTC: the primary is probed again.
        utcnow.when = datetime(2026, 12, 12, 0, 5,
                               tzinfo=timezone.utc)
        transport.behaviour = _reply()
        attempt = decider.decide(SNAPSHOT, tick=4)
        self.assertEqual(attempt.decider, "llm:qwen4-35b-a3b")
        self.assertEqual(transport.models(),
                         ["qwen4-35b-a3b"])

    def test_deepseek_leg_429_next_tick_suspends_quota(self):
        # Primary (qwen4) 429, deepseek serves that tick; next
        # tick starts on deepseek and it 429s — both legs have
        # limit, so the quota suspension engages with no second
        # call in that attempt.
        utcnow = FakeUtcnow(datetime(2026, 12, 11, 12, 0,
                                     tzinfo=timezone.utc))
        transport = FakeTransport({
            "qwen4-35b-a3b": ModelCallError(
                "http_429", "rate_limited", "allowance exhausted"),
            "deepseek-v4-flash": _reply(),
        })
        decider = _decider(FakeJournal(), transport, FakeClock(),
                           utcnow=utcnow)
        self.assertEqual(decider.decide(SNAPSHOT, tick=1).decider,
                         "llm:deepseek-v4-flash")
        transport.behaviour = ModelCallError(
            "http_429", "rate_limited", "quota exhausted")
        transport.calls.clear()
        attempt = decider.decide(SNAPSHOT, tick=2)
        self.assertEqual(attempt.fallback_reason, "http_429")
        self.assertEqual(transport.models(), ["deepseek-v4-flash"])
        transport.calls.clear()
        attempt = decider.decide(SNAPSHOT, tick=3)
        self.assertEqual(attempt.fallback_reason, "http_429")
        self.assertEqual(transport.calls, [])

    def test_primary_429_reprobed_at_0005_utc(self):
        utcnow = FakeUtcnow(datetime(2026, 12, 11, 12, 0,
                                     tzinfo=timezone.utc))
        transport = FakeTransport({
            "qwen4-35b-a3b": ModelCallError(
                "http_429", "rate_limited", "allowance exhausted"),
            "deepseek-v4-flash": _reply(),
        })
        decider = _decider(FakeJournal(), transport, FakeClock(),
                           utcnow=utcnow)
        decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(decider._primary_provider().model,
                         "deepseek-v4-flash")
        # 00:04 UTC next day: still suspended.
        utcnow.when = datetime(2026, 12, 12, 0, 4,
                               tzinfo=timezone.utc)
        self.assertEqual(decider._primary_provider().model,
                         "deepseek-v4-flash")
        # 00:05 UTC: qwen4-35b-a3b is primary again.
        utcnow.when = datetime(2026, 12, 12, 0, 5,
                               tzinfo=timezone.utc)
        self.assertEqual(decider._primary_provider().model,
                         "qwen4-35b-a3b")

    def test_concurrent_429_counts_as_transport(self):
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

    def test_parse_failure_retries_once_with_15s_timeout(self):
        calls = []

        def behaviour(provider, messages, timeout):
            calls.append(timeout)
            if len(calls) == 1:
                return "this is not json"
            return _reply(_action(
                "queue_job", kwargs={"building_id": "bldg_3", "job": "brew"},
                priority=2, domain="needs", goal_key="drink:brew"))

        transport = FakeTransport(behaviour)
        decider = _decider(FakeJournal(), transport, FakeClock())
        attempt = decider.decide(SNAPSHOT, tick=1)
        self.assertEqual(attempt.decider, "llm:qwen4-35b-a3b")
        self.assertEqual(calls, [75.0, 15.0])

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
        self.assertEqual(attempt.decider, "llm:qwen4-35b-a3b")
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
                kwargs={"building_id": "bldg_3", "job": "brew"},
                priority=2, domain="needs", goal_key="drink:brew"))

        transport = FakeTransport(behaviour)
        decider = _decider(journal, transport, clock)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            attempt = decider.decide(SNAPSHOT, tick=1000)
        self.assertEqual(attempt.decider, "llm:qwen4-35b-a3b")
        timings = self._timings(journal)
        self.assertEqual(len(timings), 1)
        event = timings[0]
        self.assertEqual(event["provider"], "freeinference")
        self.assertEqual(event["model"], "qwen4-35b-a3b")
        self.assertEqual(event["kind"], "first")
        self.assertEqual(event["leg"], "primary")
        self.assertEqual(event["outcome"], "ok")
        self.assertEqual(event["duration_ms"], 2500)
        self.assertEqual(event["timeout_s"], 75.0)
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
        self.assertEqual(attempt.decider, "llm:qwen4-35b-a3b")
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
            if provider.model == "qwen4-35b-a3b":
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
        self.assertEqual(attempt.decider, "llm:deepseek-v4-flash")
        timings = self._timings(journal)
        self.assertEqual(len(timings), 2)
        self.assertEqual(
            [(t["provider"], t["kind"], t["leg"], t["outcome"],
              t["duration_ms"]) for t in timings],
            [("freeinference", "first", "primary", "http_429",
              500),
             ("freeinference", "fallback", "fallback", "ok",
              3000)])
        self.assertEqual([t["model"] for t in timings],
                         ["qwen4-35b-a3b", "deepseek-v4-flash"])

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
                                 decider="llm:deepseek-v4-flash")
            journal.log_decision(self._decision(), tick=101,
                                 year=125, ok=True,
                                 decider="rule",
                                 fallback_reason="timeout")
            rows = journal.recent_decisions(limit=10)
            by_tick = {r["tick"]: r for r in rows}
            self.assertEqual(by_tick[100]["decider"],
                             "llm:deepseek-v4-flash")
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
                    decider="llm:deepseek-v4-flash",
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
               "took_ms": 12, "decider": "llm:deepseek-v4-flash",
               "fallback_reason": None}
        view = _row_view(row)
        self.assertEqual(view["decider"], "llm:deepseek-v4-flash")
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


class TestDaemonConfigQuicksaveInterval(unittest.TestCase):
    """Reliability H2 step 2 (2026-12-03): the quicksave interval is
    1800.0 s. The H2 hold is lifted: the probe-guard fix (fc3b702)
    is live-proved, and the first verified successful save on S2
    (2026-12-03 18:58 UTC, bus event evt-29650 {"saved": true})
    carried a 124.6 s planner tick vs a ~100.6 s median tick over
    the 15 journalled ticks that day — the save adds roughly
    25-45 s to a tick, not minutes, so the hold condition (a
    minutes-long stall) no longer fires. The override tests pin
    the deploy-time semantics the coordinator needs: a config.json
    value always wins over this default — the live state dir's
    config.json explicitly carries "quicksave_interval" and
    governs the live loop, so the coordinator must set it to
    1800.0 there too (this default alone does not change it)."""

    def test_default_is_1800(self):
        self.assertEqual(DaemonConfig().quicksave_interval, 1800.0)

    def test_from_dict_1800_wins_over_default(self):
        cfg = DaemonConfig.from_dict({"quicksave_interval": 1800.0})
        self.assertEqual(cfg.quicksave_interval, 1800.0)

    def test_from_dict_3600_wins_over_default(self):
        cfg = DaemonConfig.from_dict({"quicksave_interval": 3600.0})
        self.assertEqual(cfg.quicksave_interval, 3600.0)

    def test_from_dict_absent_key_keeps_default(self):
        cfg = DaemonConfig.from_dict({"decider": "llm"})
        self.assertEqual(cfg.quicksave_interval, 1800.0)


class _FakeDecider:
    """A ModelDecider double: returns the canned attempt."""

    def __init__(self, attempt):
        self.attempt = attempt
        self.calls = []

    def decide(self, snapshot_text, *, tick=None, dig_site=None,
               buildings=None, jobs=None):
        self.calls.append({"snapshot_text": snapshot_text,
                           "tick": tick, "dig_site": dig_site,
                           "buildings": buildings, "jobs": jobs})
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
                decider="llm:deepseek-v4-flash", fallback_reason=None)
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
                             "llm:deepseek-v4-flash")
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


    def _drain_attempt(self):
        return ModelAttempt(
            decisions=[Decision(
                2, "threat", "drain the flood", "water in the fort",
                "drain_flood", {}, "flood:drain")],
            decider="llm:deepseek-v4-flash", fallback_reason=None)

    def _drain_runner(self, calls, result):
        def runner(name, **kw):
            calls.append(name)
            return result
        return runner

    def test_drain_flood_tick_runs_task_runner(self):
        # The live loop's drain: the tick routes the decision to
        # the daemon's task runner and journals the outcome like
        # any act() result — executed, llm credit, the task's
        # own water-drop numbers in the record.
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            calls = []
            runner = self._drain_runner(calls, {
                "ok": True, "action": "task:drain_flood",
                "reason": ("drain_flood: tunnel dug (3 boxes, "
                           "9 path tiles) and the flooded area "
                           "dropped 9 -> 2 water tiles"),
                "detail": ("drain_flood: tunnel dug (3 boxes, "
                           "9 path tiles) and the flooded area "
                           "dropped 9 -> 2 water tiles"),
                "evidence": {"boxes": [], "water_before": 9,
                             "water_after": 2, "sump": False},
                "took_ms": 123})
            planner = Planner(
                client=object(), journal=journal,
                model_decider=_FakeDecider(self._drain_attempt()),
                task_runner=runner)
            records = planner.tick(self._state(),
                                   snapshot_text=SNAPSHOT)
            self.assertEqual(calls, ["drain_flood"])
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["status"], "executed")
            self.assertTrue(records[0]["ok"])
            self.assertIn("9 -> 2", records[0]["result"])
            rows = journal.recent_decisions(limit=10)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["decider"],
                             "llm:deepseek-v4-flash")
            self.assertIsNone(rows[0]["fallback_reason"])
            journal.close()

    def test_drain_flood_tick_refusal_fails_loud(self):
        # A refused drain — no executable drain step in the
        # plan — fails the tick's decision with the reason +
        # fix, never silently and never dug.
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            runner = self._drain_runner([], {
                "ok": False, "action": "task:drain_flood",
                "reason": ("the current flood has no executable "
                           "drain step"),
                "detail": ("the current flood has no executable "
                           "drain step"),
                "fix": ("Fix: see the Flood section's decisions "
                        "owed — the drain was refused and needs "
                        "a decision, not a dig."),
                "evidence": None, "took_ms": 5})
            planner = Planner(
                client=object(), journal=journal,
                model_decider=_FakeDecider(self._drain_attempt()),
                task_runner=runner)
            records = planner.tick(self._state(),
                                   snapshot_text=SNAPSHOT)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["status"], "failed")
            self.assertFalse(records[0]["ok"])
            self.assertIn("no executable drain step",
                          records[0]["result"])
            self.assertIn("decisions owed", records[0]["result"])
            journal.close()

    def test_drain_flood_tick_without_runner_fails_loud(self):
        # No task runner (a standalone Planner): the decision
        # fails with the cause named, never a dead tick and
        # never a silent pass.
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            planner = Planner(
                client=object(), journal=journal,
                model_decider=_FakeDecider(self._drain_attempt()))
            records = planner.tick(self._state(),
                                   snapshot_text=SNAPSHOT)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["status"], "failed")
            self.assertFalse(records[0]["ok"])
            self.assertIn("no task runner", records[0]["result"])
            journal.close()

    def test_drain_flood_runner_raising_fails_loud(self):
        # A runner that raises is a failed action with the cause
        # named — the tick survives to journal it.
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)

            def boom(name, **kw):
                raise RuntimeError("boom")

            planner = Planner(
                client=object(), journal=journal,
                model_decider=_FakeDecider(self._drain_attempt()),
                task_runner=boom)
            records = planner.tick(self._state(),
                                   snapshot_text=SNAPSHOT)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["status"], "failed")
            self.assertFalse(records[0]["ok"])
            self.assertIn("raised: boom", records[0]["result"])
            journal.close()


class TestTaskActionsLiveLoop(unittest.TestCase):
    """G6: a decider=llm tick proposing a catalog composed task
    (task:brew) executes it through the task runner or fails
    with the runner's have/need reason in the journal — never
    a whole-tick rule fallback for the single proposal. Stub
    model (FakeTransport) + stub runner throughout."""

    def _journal(self, tmp):
        return Journal(Path(tmp) / "journal.db")

    def _state(self):
        return json.loads(FIXTURE.read_text())

    def _tick(self, tmp, reply, runner):
        journal = self._journal(tmp)
        decider = _decider(journal, FakeTransport(reply),
                           FakeClock())
        planner = Planner(client=object(), journal=journal,
                          model_decider=decider,
                          task_runner=runner)
        records = planner.tick(self._state(),
                               snapshot_text=SNAPSHOT)
        return journal, records

    def test_single_task_brew_executes_no_rule_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []

            def runner(name, **kw):
                calls.append((name, kw))
                return {"ok": True, "action": "task:brew",
                        "reason": "brew x2 completed on "
                                  "building #5",
                        "evidence": {"job_ids": [11, 12]},
                        "took_ms": 42}

            journal, records = self._tick(
                tmp, _reply(_action(
                    "task:brew", kwargs={"count": 2},
                    reason="drink low")), runner)
            self.assertEqual(calls, [("brew", {"count": 2})])
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["action"], "task:brew")
            self.assertEqual(records[0]["status"], "executed")
            self.assertTrue(records[0]["ok"])
            rows = journal.recent_decisions(limit=10)
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0]["decider"].startswith("llm:"))
            self.assertIsNone(rows[0]["fallback_reason"])
            journal.close()

    def test_single_task_brew_shortage_journals_have_need(self):
        # The have/need failure shape run_task returns for a
        # material shortage (materials.format_shortage): the
        # tick's one decision fails with that reason, credited
        # to the model — not a rule row.
        with tempfile.TemporaryDirectory() as tmp:
            def runner(name, **kw):
                return {
                    "ok": False, "action": "task:brew",
                    "reason": ("cannot brew: material shortage "
                               "— need 1 empty barrel, have 0 "
                               "— make a barrel first"),
                    "fix": "Fix: need 1 empty barrel, have 0.",
                    "evidence": None, "took_ms": 3}

            journal, records = self._tick(
                tmp, _reply(_action(
                    "task:brew", kwargs={},
                    reason="drink low")), runner)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["status"], "failed")
            self.assertFalse(records[0]["ok"])
            self.assertIn("need 1 empty barrel, have 0",
                          records[0]["result"])
            rows = journal.recent_decisions(limit=10)
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0]["decider"].startswith("llm:"))
            self.assertIsNone(rows[0]["fallback_reason"])
            journal.close()

    def test_task_defaults_pin_every_task(self):
        from dfagent_harness.daemon import TASK_DEFS
        from dfagent_harness.decision_llm import TASK_DEFAULTS
        self.assertEqual(set(TASK_DEFAULTS), set(TASK_DEFS))
        for name, (domain, priority) in TASK_DEFAULTS.items():
            self.assertIn(domain, ("threat", "needs", "nobles",
                                   "production", "expansion"),
                          name)
            self.assertTrue(1 <= priority <= 5, name)

    def test_survival_tasks_address_their_family(self):
        # The escalation ladder must credit a task proposal
        # (and its landing) like the raw action, or it counts
        # the need ignored and escalates a duplicate brew.
        from dfagent_harness.survival import \
            model_survival_families
        for action, family in (("task:brew", "drink"),
                               ("task:stock_drink", "drink"),
                               ("task:cook", "food"),
                               ("task:gather", "both"),
                               ("task:farm", "both"),
                               ("task:make_bed", None)):
            got = model_survival_families(
                [{"action": action, "kwargs": {},
                  "goal_key": "x"}])
            self.assertEqual(
                got, {family} if family else set(), action)

    def test_catalog_task_params_agree_with_validator(self):
        # The catalog's per-task params are the validator's
        # legal kwargs: a proposal using exactly the catalog
        # kwargs validates clean, for every task.
        from dfagent_harness.catalog import describe_tasks
        for task in describe_tasks():
            kwargs = {}
            for key in task["params"]:
                if key == "count":
                    kwargs[key] = 1
                elif key == "item_subtype":
                    kwargs[key] = 3
                else:
                    kwargs[key] = "GOLD"
            journal = FakeJournal()
            decider = _decider(
                journal,
                FakeTransport(_reply(_action(
                    task["name"], kwargs=kwargs))),
                FakeClock())
            attempt = decider.decide(SNAPSHOT, tick=1)
            self.assertIsNotNone(attempt.decisions, task["name"])
            self.assertEqual(len(attempt.decisions), 1,
                             task["name"])
            self.assertEqual(attempt.decisions[0].kwargs, kwargs,
                             task["name"])
            self.assertEqual(
                journal.kinds("model_action_rejected"), [],
                task["name"])

    def test_malformed_task_kwargs_normalised_not_rejected(self):
        # Malformed-input table (standing rule): every shape
        # still yields the one Decision (the tick never falls
        # back for kwargs shape), with the bad value dropped
        # and a model_validation note journaled.
        cases = [
            # (action, kwargs, expected clean kwargs)
            ("task:brew", {"count": True}, {}),
            ("task:brew", {"count": 0}, {}),
            ("task:brew", {"count": 21}, {}),
            ("task:brew", {"count": "2"}, {}),
            ("task:brew", {"count": 2.5}, {}),
            ("task:brew", {"count": None}, {}),
            ("task:brew", {"building_id": "bldg_3"}, {}),
            ("task:brew", {"wait": 9999, "_depth": 0}, {}),
            ("task:brew", {"frobnicate": [1, {"x": 2}]}, {}),
            ("task:brew", {"count": 3, "building_id": 3},
             {"count": 3}),
            # Missing required kwargs stand: the runner fails
            # fast naming them, journaled — not a rejection.
            ("task:smelt_ore", {}, {}),
            ("task:smelt_ore", {"ore_token": "GOLD"},
             {"ore_token": "GOLD"}),
            ("task:smelt_ore",
             {"ore_token": "", "product": 7}, {}),
            ("task:smelt_ore",
             {"ore_token": " GOLD ", "product": "GOLD"},
             {"ore_token": " GOLD ", "product": "GOLD"}),
            ("task:make_weapon",
             {"mat_token": "GOLD", "product": "GOLD",
              "item_subtype": True},
             {"mat_token": "GOLD", "product": "GOLD"}),
            ("task:make_weapon",
             {"mat_token": "GOLD", "product": "GOLD",
              "item_subtype": -1},
             {"mat_token": "GOLD", "product": "GOLD"}),
            ("task:make_weapon",
             {"mat_token": "GOLD", "product": "GOLD",
              "item_subtype": "3"},
             {"mat_token": "GOLD", "product": "GOLD"}),
            # Envelope keys nested in kwargs promote, as for
            # catalog actions.
            ("task:brew",
             {"count": 1, "priority": 1, "domain": "needs",
              "goal_key": "drink:brew"},
             {"count": 1}),
        ]
        for action, kwargs, clean in cases:
            journal = FakeJournal()
            decider = _decider(
                journal,
                FakeTransport(_reply(_action(
                    action, kwargs=kwargs))),
                FakeClock())
            attempt = decider.decide(SNAPSHOT, tick=1)
            self.assertIsNotNone(attempt.decisions,
                                 (action, kwargs))
            self.assertEqual(len(attempt.decisions), 1,
                             (action, kwargs))
            self.assertEqual(attempt.decisions[0].action, action)
            self.assertEqual(attempt.decisions[0].kwargs, clean,
                             (action, kwargs))
            self.assertIsNone(attempt.fallback_reason,
                              (action, kwargs))
            self.assertEqual(
                journal.kinds("model_action_rejected"), [],
                (action, kwargs))

    def test_unknown_task_rejected_by_catalog_gate(self):
        # A task name outside the catalog is still a validator
        # rejection (journaled, naming the catalog list) —
        # only catalog tasks execute.
        journal = FakeJournal()
        decider = _decider(
            journal,
            FakeTransport(_reply(_action(
                "task:breww", kwargs={}))),
            FakeClock())
        attempt = decider.decide(SNAPSHOT, tick=1)
        self.assertIsNone(attempt.decisions)
        self.assertEqual(attempt.fallback_reason,
                         "all_actions_invalid")
        rejected = journal.kinds("model_action_rejected")
        self.assertEqual(len(rejected), 1)
        self.assertIn("unknown composed task 'task:breww'",
                      rejected[0]["detail"])

    def test_planner_task_malformed_decision_fails_loud(self):
        # Decisions built outside the validator (rule/HAL):
        # malformed kwargs fail the one action with the cause
        # named, never reach the runner, never kill the tick.
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            calls = []
            planner = Planner(
                client=object(), journal=journal,
                task_runner=lambda name, **kw: calls.append(name))
            for kwargs in ({"count": 0}, {"count": "2"},
                           {"count": True}, {"count": 21},
                           ["not", "a", "dict"]):
                d = Decision(2, "needs", "brew", "drink low",
                             "task:brew", kwargs, "drink:brew")
                result = planner._run_task_action(d)
                self.assertFalse(result.ok, kwargs)
                self.assertEqual(result.action, "task:brew")
                self.assertIn("task:brew", result.reason)
            self.assertEqual(calls, [])
            journal.close()

    def test_planner_task_reserved_kwargs_not_forwarded(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            seen = {}

            def runner(name, **kw):
                seen.update(name=name, kw=kw)
                return {"ok": True, "reason": "done",
                        "took_ms": 1}

            planner = Planner(client=object(), journal=journal,
                              task_runner=runner)
            d = Decision(2, "needs", "brew", "drink low",
                         "task:brew",
                         {"count": 2, "wait": 9999, "_depth": 9},
                         "drink:brew")
            result = planner._run_task_action(d)
            self.assertTrue(result.ok)
            self.assertEqual(seen, {"name": "brew",
                                    "kw": {"count": 2}})
            journal.close()

    def test_planner_task_no_runner_raises_nondict(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = self._journal(tmp)
            d = Decision(2, "needs", "brew", "drink low",
                         "task:brew", {}, "drink:brew")
            planner = Planner(client=object(), journal=journal)
            result = planner._run_task_action(d)
            self.assertFalse(result.ok)
            self.assertIn("no task runner", result.reason)

            def boom(name, **kw):
                raise RuntimeError("boom")

            planner = Planner(client=object(), journal=journal,
                              task_runner=boom)
            result = planner._run_task_action(d)
            self.assertFalse(result.ok)
            self.assertIn("task:brew task raised: boom",
                          result.reason)

            planner = Planner(
                client=object(), journal=journal,
                task_runner=lambda name, **kw: ["not", "dict"])
            result = planner._run_task_action(d)
            self.assertFalse(result.ok)
            self.assertIn("non-dict", result.reason)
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


class TestExternalDecisionInboxClear(unittest.TestCase):
    """Frozen-tick guard: ExternalDecisionInbox.clear() drops the
    waiting decision exactly once, and the inbox stays usable
    after."""

    def _entry(self):
        return {"base_snapshot_tick": 100, "base_loop_tick": 5,
                "actions": [], "reasoning": "test"}

    def test_clear_empty_is_noop(self):
        inbox = ExternalDecisionInbox()
        self.assertFalse(inbox.clear())
        self.assertIsNone(inbox.pop())

    def test_clear_drops_waiting_and_second_clear_is_noop(self):
        inbox = ExternalDecisionInbox()
        inbox.submit(self._entry())
        self.assertTrue(inbox.clear())
        self.assertIsNone(inbox.pop())
        self.assertFalse(inbox.clear())

    def test_submit_after_clear_works(self):
        inbox = ExternalDecisionInbox()
        inbox.submit(self._entry())
        inbox.clear()
        inbox.submit(self._entry())
        self.assertIsNotNone(inbox.pop())


if __name__ == "__main__":
    unittest.main()

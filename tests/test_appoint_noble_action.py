"""Offline tests for the appoint_noble catalog action.

The nobles screen is driven with keys against the game window, so
the action is tested against a patched ``ui.appoint_noble``: the
tests assert the action's gates (nothing is sent when it refuses),
its mapping of a UI refusal to a named failure, and the catalog
route's contract.
"""

import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import actions, catalog  # noqa: E402


def _fake_client():
    return mock.Mock()


def test_unknown_noble_refused_before_any_ui(monkeypatch):
    monkeypatch.setenv("DF_AGENT_DISPLAY", ":99")
    with mock.patch("dfagent_harness.ui.appoint_noble",
                    side_effect=AssertionError("must not open the "
                                               "screen")) as ui:
        with pytest.raises(actions._Fail) as caught:
            actions.appoint_noble(_fake_client(), "king", 15196)
    assert caught.value.kind == "precondition"
    assert "unknown noble position" in caught.value.reason
    assert ui.call_count == 0


def test_missing_display_is_a_refusal(monkeypatch):
    monkeypatch.delenv("DF_AGENT_DISPLAY", raising=False)
    with mock.patch("dfagent_harness.ui.appoint_noble",
                    side_effect=AssertionError("must not open the "
                                               "screen")) as ui:
        with pytest.raises(actions._Fail) as caught:
            actions.appoint_noble(_fake_client(), "manager", 15196)
    assert caught.value.kind == "precondition"
    assert "no display configured" in caught.value.reason
    assert "DF_AGENT_DISPLAY" in caught.value.reason
    assert ui.call_count == 0


def test_display_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("DF_AGENT_DISPLAY", ":77")
    with mock.patch("dfagent_harness.ui.appoint_noble",
                    return_value={"ok": True,
                                  "reason": "appointed",
                                  "appointed": {"unit_id": 15196}}) as ui:
        out = actions.appoint_noble(_fake_client(), "manager", 15196)
    assert out.ok is True
    assert out.action == "appoint_noble"
    assert ui.call_args.args[3] == ":77"
    assert out.after["appointed"] == {"unit_id": 15196}


def test_explicit_display_wins(monkeypatch):
    monkeypatch.setenv("DF_AGENT_DISPLAY", ":77")
    with mock.patch("dfagent_harness.ui.appoint_noble",
                    return_value={"ok": True, "reason": "appointed",
                                  "appointed": None}) as ui:
        actions.appoint_noble(_fake_client(), "broker", 15196,
                              display=":88")
    assert ui.call_args.args[3] == ":88"


def test_ui_refusal_is_a_named_failure(monkeypatch):
    monkeypatch.setenv("DF_AGENT_DISPLAY", ":99")
    with mock.patch("dfagent_harness.ui.appoint_noble",
                    return_value={"ok": False,
                                  "reason": "Udib is Melancholy — "
                                            "insane dwarves never appear",
                                  "appointed": None}):
        with pytest.raises(actions._Fail) as caught:
            actions.appoint_noble(_fake_client(), "manager", 13521)
    assert caught.value.kind == "verification"
    assert "Melancholy" in caught.value.reason


def test_ui_crash_is_a_transport_failure(monkeypatch):
    monkeypatch.setenv("DF_AGENT_DISPLAY", ":99")
    with mock.patch("dfagent_harness.ui.appoint_noble",
                    side_effect=RuntimeError("xdotool exploded")):
        with pytest.raises(actions._Fail) as caught:
            actions.appoint_noble(_fake_client(), "manager", 15196)
    assert caught.value.kind == "transport"
    assert "xdotool exploded" in caught.value.reason


def test_typed_unit_id_is_accepted(monkeypatch):
    monkeypatch.setenv("DF_AGENT_DISPLAY", ":99")
    with mock.patch("dfagent_harness.ui.appoint_noble",
                    return_value={"ok": True, "reason": "appointed",
                                  "appointed": None}) as ui:
        out = actions.appoint_noble(_fake_client(), "manager", 5407)
    assert out.ok is True
    assert ui.call_args.args[2] == 5407


def test_bad_unit_is_refused():
    with pytest.raises(actions._Fail) as caught:
        actions.appoint_noble(_fake_client(), "manager", "not-a-unit")
    assert caught.value.kind == "precondition"


def test_catalog_route_names_the_display_rule():
    entry = catalog.describe("appoint_noble")
    assert entry["name"] == "appoint_noble"
    assert "DF_AGENT_DISPLAY" in entry["params"]["display"]["about"]
    assert any("display" in c for c in entry["constraints"])
    assert "appoint_noble" in actions.ACTIONS


def test_registered_in_the_catalog_and_action_defaults():
    from dfagent_harness.decision_llm import ACTION_DEFAULTS
    assert "appoint_noble" in ACTION_DEFAULTS
    assert actions.ACTIONS["appoint_noble"] is actions.appoint_noble
    assert "appoint_noble" in actions.__all__


def test_unit_is_not_truncated_or_negative():
    # int(15196.9) would silently seat unit 15196; a float, a
    # negative and a bool are all refusals before any screen opens.
    for bad in (15196.9, 15196.0, -1, True, None, "15196.9", ""):
        with pytest.raises(actions._Fail) as caught:
            actions.appoint_noble(_fake_client(), "manager", bad,
                                  display=":77")
        assert caught.value.kind == "precondition", bad

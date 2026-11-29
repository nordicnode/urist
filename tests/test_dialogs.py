"""Offline tests for the dialog-handling module (dialogs.py).

Live verification (a real modal dismissed programmatically, and a
game-committing modal refused) is in the coordinator log
(2026-11-26): textviewer dismissed via dfhack.screen.dismiss, trade
screen (tradegoods/NoTraders) named and returned as a failure.
Topicmeeting resolution (dipscript jump to the farewell step) is
proven live 2026-11-27 on the scratch fort (coordinator log):
cur_step 3 -> 4, bye textviewer appeared, game set cur_step to -1,
liaison left, clock ran 6000+ ticks with no re-presentation.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.dialogs import (
    ALLOWLIST,
    advance,
    classify_focus,
    resolve_topicmeeting,
)


def test_classify_non_modal():
    kind, dismissable, _ = classify_focus("dwarfmode/Default")
    assert kind == "non_modal"
    assert dismissable is False
    kind, dismissable, _ = classify_focus("title")
    assert kind == "non_modal"


def test_classify_dismissable():
    # Every allowlist entry that is dismissable classifies as such.
    for prefix, (ok, _reason) in ALLOWLIST.items():
        if ok:
            kind, dismissable, _ = classify_focus(prefix)
            assert kind == "dismissable", prefix
            assert dismissable is True
    # Sub-screens inherit the parent's classification (prefix match).
    # topicmeeting is UNDISMISSABLE in the plain-dismiss sense
    # (proven live 2026-11-27: screen.dismiss re-creates it every
    # tick) — its sub-screens inherit that refusal. It is still
    # resolvable programmatically via resolve_topicmeeting() (the
    # dipscript jump), which advance() routes to; the allowlist
    # entry only governs plain dismissal.
    kind, dismissable, _ = classify_focus("topicmeeting_takerequests")
    assert kind == "undismissable"
    assert dismissable is False


def test_classify_unknown_refused():
    # Anything not in the allowlist is refused by default — an unknown
    # modal is never dismissed.
    kind, dismissable, reason = classify_focus("tradegoods/NoTraders")
    assert kind == "unknown"
    assert dismissable is False
    assert "not in the dialog allowlist" in reason
    kind, dismissable, _ = classify_focus("some_new_modal_xyz")
    assert kind == "unknown"
    assert dismissable is False


def test_classify_empty():
    kind, dismissable, _ = classify_focus(None)
    assert kind == "unknown"
    assert dismissable is False
    kind, dismissable, _ = classify_focus("")
    assert kind == "unknown"


def test_allowlist_has_meeting_and_textviewer():
    # The two proven blocking cases are in the allowlist. textviewer
    # is dismissable (proven live); topicmeeting is in the allowlist
    # as UNDISMISSABLE (proven live 2026-11-27: screen.dismiss
    # re-creates it every tick — it needs the menu choice).
    assert "topicmeeting" in ALLOWLIST
    assert ALLOWLIST["topicmeeting"][0] is False
    assert "textviewer" in ALLOWLIST
    assert ALLOWLIST["textviewer"][0] is True


class _FakeClient:
    """Stand-in for DFHackClient: returns a canned Lua result."""

    def __init__(self, result):
        self.result = result
        self.codes = []

    def run_lua_json(self, code, timeout=None):
        self.codes.append(code)
        return dict(self.result)


def test_resolve_topicmeeting_success():
    audit = {"ok": True, "before": {"cur_step": 3, "n_steps": 5},
             "write_readback": 4,
             "dismiss": {"child_dismissed": True,
                         "parent_dismissed": True}}
    client = _FakeClient(audit)
    out = resolve_topicmeeting(client)
    assert out.get("ok") is True
    assert out.get("write_readback") == 4
    # The real Lua helper was sent (not a stub): it carries the
    # dipscript jump (cur_step write + step scan + dismiss).
    code = client.codes[0]
    assert "script_steps" in code
    assert "cur_step" in code
    assert "dfhack.screen.dismiss" in code


def test_resolve_topicmeeting_refusal_passes_through():
    # When the route does not apply (last step is not a farewell
    # textviewer) the helper refuses and nothing is written; the
    # caller must surface the refusal, not dismiss.
    audit = {"ok": False,
             "reason": "last dipscript step is not a farewell textviewer"}
    client = _FakeClient(audit)
    out = resolve_topicmeeting(client)
    assert out.get("ok") is False
    assert "farewell" in out.get("reason", "")


def test_resolve_meeting_lua_refuses_non_bye_last_step():
    # The Lua helper's refusal condition is in the source: a last
    # step whose next_step_idx is not -1, or with no filename, is
    # refused (nothing written). Pins the route's shape.
    lua_path = (Path(__file__).resolve().parent.parent / "src"
                / "dfagent_harness" / "lua" / "resolve_meeting.lua")
    src = lua_path.read_text()
    assert "next_step_idx" in src
    assert "next_idx ~= -1" in src
    assert "filename" in src
    assert "meeting.cur_step = n - 1" in src


def test_advance_routes_topicmeeting_to_resolve(monkeypatch):
    # advance() routes a blocking topicmeeting to resolve_topicmeeting
    # (not to plain dismiss), then re-checks: the bye textviewer is
    # cleared by the next round and the clock runs.
    import dfagent_harness.dialogs as dialogs

    calls = {"resolve": 0, "dismiss": 0, "checks": 0}

    def fake_is_blocking(client, wait_s=2.0):
        calls["checks"] += 1
        if calls["checks"] == 1:
            return {"blocked": True, "focus": "topicmeeting",
                    "kind": "undismissable", "reason": "meeting"}
        return {"blocked": False, "focus": "dwarfmode/Default"}

    def fake_resolve(client):
        calls["resolve"] += 1
        return {"ok": True, "before": {"cur_step": 3, "n_steps": 5},
                "write_readback": 4}

    def fake_dismiss(client):
        calls["dismiss"] += 1
        raise AssertionError("plain dismiss must not run on a meeting")

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "resolve_topicmeeting", fake_resolve)
    monkeypatch.setattr(dialogs, "dismiss_current", fake_dismiss)
    out = advance(None)
    assert out.get("ok") is True
    assert calls["resolve"] == 1
    assert calls["dismiss"] == 0
    assert out["cleared"][0].get("focus") == "topicmeeting"
    assert out["cleared"][0].get("write_readback") == 4


def test_advance_topicmeeting_refusal_is_a_failure(monkeypatch):
    # When the resolution route does not apply, advance() fails
    # loudly naming the meeting — it never falls through to a
    # plain dismiss or a keypress.
    import dfagent_harness.dialogs as dialogs

    def fake_is_blocking(client, wait_s=2.0):
        return {"blocked": True, "focus": "topicmeeting",
                "kind": "undismissable", "reason": "meeting"}

    def fake_resolve(client):
        return {"ok": False,
                "reason": "last dipscript step is not a farewell textviewer"}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "resolve_topicmeeting", fake_resolve)
    out = advance(None)
    assert out.get("ok") is False
    assert out.get("blocked_by") == "topicmeeting"
    assert "farewell" in out.get("reason", "")


def test_advance_topicmeeting_surfaced_when_depot(monkeypatch):
    # With a depot and a leader, a liaison meeting is SURFACED to
    # the agent (the fort can use the trade agreement) instead of
    # auto-ended: advance() returns a failure naming the meeting
    # with the liaison summary, and resolve_topicmeeting never runs.
    import dfagent_harness.dialogs as dialogs

    calls = {"resolve": 0}

    def fake_is_blocking(client, wait_s=2.0):
        return {"blocked": True, "focus": "topicmeeting",
                "kind": "undismissable", "reason": "meeting"}

    def fake_resolve(client):
        calls["resolve"] += 1
        raise AssertionError("a surfaced meeting must not be resolved")

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "resolve_topicmeeting", fake_resolve)
    out = advance(None, has_depot=True, leader_available=True)
    assert out.get("ok") is False
    assert out.get("blocked_by") == "topicmeeting"
    assert calls["resolve"] == 0
    liaison = out.get("liaison")
    assert liaison is not None
    assert liaison.get("is_meeting") is True
    assert liaison.get("recommendation") == "surface_to_agent"
    assert "trade agreement" in liaison.get("summary", "")


def test_advance_topicmeeting_resolved_without_depot(monkeypatch):
    # Without a depot there is nothing to gain from the meeting:
    # it is ended with the proven dipscript jump, as before.
    import dfagent_harness.dialogs as dialogs

    calls = {"resolve": 0}

    def fake_is_blocking(client, wait_s=2.0):
        if calls["resolve"] == 0:
            return {"blocked": True, "focus": "topicmeeting",
                    "kind": "undismissable", "reason": "meeting"}
        return {"blocked": False, "focus": "dwarfmode/Default"}

    def fake_resolve(client):
        calls["resolve"] += 1
        return {"ok": True, "before": {"cur_step": 3, "n_steps": 5},
                "write_readback": 4}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "resolve_topicmeeting", fake_resolve)
    out = advance(None, has_depot=False, leader_available=True)
    assert out.get("ok") is True
    assert calls["resolve"] == 1
    assert out.get("liaison") is None


def test_advance_topicmeeting_resolved_without_leader(monkeypatch):
    # A depot with no leader available also ends the meeting: the
    # liaison may leave unhappy and no agreement is made.
    import dfagent_harness.dialogs as dialogs

    calls = {"resolve": 0}

    def fake_is_blocking(client, wait_s=2.0):
        if calls["resolve"] == 0:
            return {"blocked": True, "focus": "topicmeeting",
                    "kind": "undismissable", "reason": "meeting"}
        return {"blocked": False, "focus": "dwarfmode/Default"}

    def fake_resolve(client):
        calls["resolve"] += 1
        return {"ok": True, "before": {"cur_step": 3, "n_steps": 5},
                "write_readback": 4}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "resolve_topicmeeting", fake_resolve)
    out = advance(None, has_depot=True, leader_available=False)
    assert out.get("ok") is True
    assert calls["resolve"] == 1
    assert out.get("liaison") is None


def test_advance_trade_screen_refusal_names_state(monkeypatch):
    # R2-5: a refused trade screen is named with its state, not
    # just its focus string. trade_state + trade_route are
    # attached, and the screen is NOT dismissed.
    import dfagent_harness.dialogs as dialogs

    caravan = {"id": 1, "race": "Human",
               "civ_name": "The Kingdom of Men", "state": "at_depot",
               "state_raw": "TradeStateAtDepot",
               "time_remaining_ticks": 24000, "days_remaining": 20,
               "casualty": False, "hardship": False,
               "seized": False, "offended": False,
               "summary": "Human caravan from The Kingdom of Men "
                          "at the depot, 20 day(s) remaining"}

    def fake_is_blocking(client, wait_s=2.0):
        return {"blocked": True, "focus": "tradegoods",
                "kind": "unknown",
                "reason": "focus 'tradegoods' is not in the "
                          "dialog allowlist"}

    def fake_dismiss(client):
        raise AssertionError("trade screen must not be dismissed")

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "dismiss_current", fake_dismiss)
    out = advance(None, caravan=caravan)
    assert out.get("ok") is False
    assert out.get("blocked_by") == "tradegoods"
    assert "Human caravan" in out.get("trade_state", "")
    assert "at the depot" in out.get("trade_state", "")
    assert out.get("trade_route", {}).get("action") == "refuse"


def test_advance_trade_screen_refusal_without_caravan(monkeypatch):
    # No caravan known: the refusal still names the screen (from
    # the focus alone) and refuses it.
    import dfagent_harness.dialogs as dialogs

    def fake_is_blocking(client, wait_s=2.0):
        return {"blocked": True, "focus": "tradegoods",
                "kind": "unknown",
                "reason": "focus 'tradegoods' is not in the "
                          "dialog allowlist"}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    out = advance(None)
    assert out.get("ok") is False
    assert out.get("blocked_by") == "tradegoods"
    assert "trade" in out.get("trade_state", "").lower()
    assert out.get("trade_route", {}).get("action") == "refuse"

# LP-16: the game-over region-export prompt (viewscreen_export_regionst,
# focus "export_region"). Found live 2026-11-29: the daemon dismissed a
# textviewer into export_region and stalled on dialog_blocked — the
# allowlist had no route for it. It is dismissable: the fort is already
# dead when it appears, dismissing skips the optional Legends export
# files and commits nothing about the fort (see DIALOGS.md).


def test_classify_export_region_dismissable():
    kind, dismissable, reason = classify_focus("export_region")
    assert kind == "dismissable"
    assert dismissable is True
    assert "game-over" in reason
    # Prefix match: sub-screens inherit the parent's classification.
    kind, dismissable, _ = classify_focus("export_region/foo")
    assert kind == "dismissable"
    assert dismissable is True
    assert "export_region" in ALLOWLIST
    assert ALLOWLIST["export_region"][0] is True


def test_classify_focus_malformed_inputs():
    # Malformed-input table (repo rule, AGENTS.md): classify_focus
    # parses an untrusted focus string (Lua JSON from the probe), so
    # every non-string / wrong-case / wrong-whitespace input must be
    # "unknown", never matched and never raising.
    cases = [
        None,           # no focus at all
        "",             # empty string
        123,            # non-string: a number
        ["export_region"],  # non-string: a list
        {"focus": "export_region"},  # non-string: a dict
        "EXPORT_REGION",  # focus strings are lowercase; case matters
        " export_region",  # leading whitespace is not the screen
    ]
    # Note: anything that STARTS with a known prefix still matches
    # (sub-screen inheritance) — so "export_region/foo" and even
    # "export_region\n" classify dismissable, by design. Only
    # inputs that do not start with a known prefix are unknown.
    assert classify_focus("export_region\n")[0] == "dismissable"
    for bad in cases:
        kind, dismissable, _ = classify_focus(bad)
        assert kind == "unknown", bad
        assert dismissable is False
    # And the valid forms still classify after the hardening.
    assert classify_focus("export_region")[0] == "dismissable"
    assert classify_focus("textviewer")[0] == "dismissable"
    assert classify_focus("dwarfmode/Default")[0] == "non_modal"


def test_advance_dismisses_export_region_and_flags_game_over(monkeypatch):
    # advance() dismisses a blocking export_region by the proven
    # textviewer route (plain screen.dismiss) and flags game_over,
    # so the daemon can stop the loop cleanly instead of spinning
    # no-fort ticks on the title screen. The next round sees the
    # title screen (non-modal, clock "advancing" per is_blocking)
    # and returns ok.
    import dfagent_harness.dialogs as dialogs

    calls = {"dismiss": 0, "checks": 0}

    def fake_is_blocking(client, wait_s=2.0):
        calls["checks"] += 1
        if calls["checks"] == 1:
            return {"blocked": True, "focus": "export_region",
                    "kind": "dismissable",
                    "reason": "game-over region-export prompt"}
        return {"blocked": False, "focus": "title"}

    def fake_dismiss(client):
        calls["dismiss"] += 1
        return {"focus_before": "export_region", "focus_after": "title",
                "dismissed": True, "removed": True, "screen": "vs"}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "dismiss_current", fake_dismiss)
    out = advance(None)
    assert out.get("ok") is True
    assert calls["dismiss"] == 1
    assert out.get("game_over") is True
    assert out["cleared"][0].get("focus") == "export_region"
    assert out["cleared"][0].get("focus_after") == "title"
    assert out.get("blocked_by") is None


def test_advance_export_region_dismiss_failure_is_not_game_over(monkeypatch):
    # A dismiss that does not remove the screen is a stuck modal,
    # not a game over: ok False, blocked_by names it, and the flag
    # stays False — the daemon must not stop cleanly on a screen
    # that is still up.
    import dfagent_harness.dialogs as dialogs

    def fake_is_blocking(client, wait_s=2.0):
        return {"blocked": True, "focus": "export_region",
                "kind": "dismissable",
                "reason": "game-over region-export prompt"}

    def fake_dismiss(client):
        return {"focus_before": "export_region",
                "focus_after": "export_region",
                "dismissed": False, "removed": False, "screen": "vs"}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "dismiss_current", fake_dismiss)
    out = advance(None)
    assert out.get("ok") is False
    assert out.get("blocked_by") == "export_region"
    assert out.get("game_over") is False


def test_advance_textviewer_dismiss_is_not_game_over(monkeypatch):
    # The flag is export_region-only: an ordinary dismissable
    # screen (textviewer) clears with game_over False, so a live
    # fort never trips the daemon's clean-stop path.
    import dfagent_harness.dialogs as dialogs

    calls = {"checks": 0}

    def fake_is_blocking(client, wait_s=2.0):
        calls["checks"] += 1
        if calls["checks"] == 1:
            return {"blocked": True, "focus": "textviewer",
                    "kind": "dismissable", "reason": "announcement"}
        return {"blocked": False, "focus": "dwarfmode/Default"}

    def fake_dismiss(client):
        return {"focus_before": "textviewer",
                "focus_after": "dwarfmode/Default",
                "dismissed": True, "removed": True, "screen": "vs"}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "dismiss_current", fake_dismiss)
    out = advance(None)
    assert out.get("ok") is True
    assert out.get("game_over") is False
    assert out["cleared"][0].get("focus") == "textviewer"

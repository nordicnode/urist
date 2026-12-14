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
    AdvanceStepError,
    advance,
    capture_held_textviewer,
    classify_focus,
    dismiss_current,
    is_blocking,
    is_game_over_textviewer,
    is_report_textviewer,
    journal_detail,
    resolve_topicmeeting,
    textviewer_capture_detail,
    textviewer_gate_decision,
)
from dfhack_rpc.errors import TransportError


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
    # (not to plain dismiss). VG-36c: the resolve returns
    # dismiss_pending — the bye textviewer appears only once the
    # game runs its event loop, i.e. next tick — so advance()
    # returns after the resolve instead of looping to re-check a
    # meeting that cannot have changed yet.
    import dfagent_harness.dialogs as dialogs

    calls = {"resolve": 0, "dismiss": 0, "checks": 0}

    def fake_is_blocking(client, *, prev_tick=None):
        calls["checks"] += 1
        return {"blocked": True, "focus": "topicmeeting",
                "kind": "undismissable", "reason": "meeting",
                "tick_after": 403300}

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
    assert out.get("ok") is False
    assert out.get("dismiss_pending") is True
    assert calls["resolve"] == 1
    assert calls["dismiss"] == 0
    assert calls["checks"] == 1
    assert out["cleared"][0].get("focus") == "topicmeeting"
    assert out["cleared"][0].get("write_readback") == 4
    assert out.get("tick") == 403300


def test_advance_topicmeeting_refusal_is_a_failure(monkeypatch):
    # When the resolution route does not apply, advance() fails
    # loudly naming the meeting — it never falls through to a
    # plain dismiss or a keypress.
    import dfagent_harness.dialogs as dialogs

    def fake_is_blocking(client, *, prev_tick=None):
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

    def fake_is_blocking(client, *, prev_tick=None):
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
    # it is ended with the proven dipscript jump, as before —
    # VG-36c: the resolve returns dismiss_pending (the bye
    # textviewer is verified next tick), not ok.
    import dfagent_harness.dialogs as dialogs

    calls = {"resolve": 0}

    def fake_is_blocking(client, *, prev_tick=None):
        return {"blocked": True, "focus": "topicmeeting",
                "kind": "undismissable", "reason": "meeting",
                "tick_after": 403300}

    def fake_resolve(client):
        calls["resolve"] += 1
        return {"ok": True, "before": {"cur_step": 3, "n_steps": 5},
                "write_readback": 4}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "resolve_topicmeeting", fake_resolve)
    out = advance(None, has_depot=False, leader_available=True)
    assert out.get("ok") is False
    assert out.get("dismiss_pending") is True
    assert calls["resolve"] == 1
    assert out.get("liaison") is None


def test_advance_topicmeeting_resolved_without_leader(monkeypatch):
    # A depot with no leader available also ends the meeting: the
    # liaison may leave unhappy and no agreement is made.
    # VG-36c: the resolve returns dismiss_pending, as above.
    import dfagent_harness.dialogs as dialogs

    calls = {"resolve": 0}

    def fake_is_blocking(client, *, prev_tick=None):
        return {"blocked": True, "focus": "topicmeeting",
                "kind": "undismissable", "reason": "meeting",
                "tick_after": 403300}

    def fake_resolve(client):
        calls["resolve"] += 1
        return {"ok": True, "before": {"cur_step": 3, "n_steps": 5},
                "write_readback": 4}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "resolve_topicmeeting", fake_resolve)
    out = advance(None, has_depot=True, leader_available=False)
    assert out.get("ok") is False
    assert out.get("dismiss_pending") is True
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

    def fake_is_blocking(client, *, prev_tick=None):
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

    def fake_is_blocking(client, *, prev_tick=None):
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


def test_classify_option_dismissable():
    # VG-57: the Esc main menu (viewscreen_optionst, focus
    # "option" — live-observed, daemon event 3347, 2026-12-02)
    # is dismissable: its items act only on an explicit menu
    # choice, which screen.dismiss never makes, and the
    # coordinator dismissed it live the same day via the proven
    # screen.dismiss path (loop resumed, appoint retry succeeded).
    kind, dismissable, reason = classify_focus("option")
    assert kind == "dismissable"
    assert dismissable is True
    assert "option" in ALLOWLIST
    assert ALLOWLIST["option"][0] is True
    assert "3347" in reason


def test_classify_noblelist_dismissable():
    # VG-57: the nobles list screen (focus "layer_noblelist/List"
    # — live-observed, daemon event 2013, 2026-12-02 03:00 UTC)
    # is dismissable: closing it without choosing commits nothing
    # (an appointment only commits on the chooser Return, and with
    # this focus topmost no chooser is open). The key is the full
    # observed focus string, not the "layer_noblelist" prefix: no
    # other layer_noblelist sub-focus has been observed live, so
    # the bare prefix stays unknown/refused by default.
    kind, dismissable, _ = classify_focus("layer_noblelist/List")
    assert kind == "dismissable"
    assert dismissable is True
    assert "layer_noblelist/List" in ALLOWLIST
    assert ALLOWLIST["layer_noblelist/List"][0] is True
    kind, dismissable, _ = classify_focus("layer_noblelist")
    assert kind == "unknown"
    assert dismissable is False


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

    def fake_is_blocking(client, *, prev_tick=None):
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

    def fake_is_blocking(client, *, prev_tick=None):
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


def test_advance_dismisses_option(monkeypatch):
    # VG-57: advance() dismisses a blocking Esc main menu
    # (focus "option" — live-observed, daemon event 3347) by the
    # proven screen.dismiss path, and the next round sees the map
    # view (clock advancing) and returns ok. No game_over flag:
    # the fort is alive under the menu, unlike export_region.
    import dfagent_harness.dialogs as dialogs

    calls = {"dismiss": 0, "checks": 0}

    def fake_is_blocking(client, *, prev_tick=None):
        calls["checks"] += 1
        if calls["checks"] == 1:
            return {"blocked": True, "focus": "option",
                    "kind": "dismissable",
                    "reason": "Esc main menu"}
        return {"blocked": False, "focus": "dwarfmode/Default"}

    def fake_dismiss(client):
        calls["dismiss"] += 1
        return {"focus_before": "option",
                "focus_after": "dwarfmode/Default",
                "dismissed": True, "removed": True, "screen": "vs"}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "dismiss_current", fake_dismiss)
    out = advance(None)
    assert out.get("ok") is True
    assert calls["dismiss"] == 1
    assert out.get("game_over") is False
    assert out["cleared"][0].get("focus") == "option"
    assert out["cleared"][0].get("focus_after") == "dwarfmode/Default"
    assert out.get("blocked_by") is None


def test_advance_dismisses_noblelist(monkeypatch):
    # VG-57: advance() dismisses a blocking nobles list screen
    # (focus "layer_noblelist/List" — live-observed, daemon event
    # 2013) the same way: plain screen.dismiss, no game_over flag
    # (the fort is alive under it; the appointment is simply
    # abandoned — no chooser Return was made, so nothing was
    # committed). Live dismiss proof for this exact screen is
    # still owed; this test pins the routing only.
    import dfagent_harness.dialogs as dialogs

    calls = {"dismiss": 0, "checks": 0}

    def fake_is_blocking(client, *, prev_tick=None):
        calls["checks"] += 1
        if calls["checks"] == 1:
            return {"blocked": True, "focus": "layer_noblelist/List",
                    "kind": "dismissable",
                    "reason": "nobles list screen"}
        return {"blocked": False, "focus": "dwarfmode/Default"}

    def fake_dismiss(client):
        calls["dismiss"] += 1
        return {"focus_before": "layer_noblelist/List",
                "focus_after": "dwarfmode/Default",
                "dismissed": True, "removed": True, "screen": "vs"}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "dismiss_current", fake_dismiss)
    out = advance(None)
    assert out.get("ok") is True
    assert calls["dismiss"] == 1
    assert out.get("game_over") is False
    assert out["cleared"][0].get("focus") == "layer_noblelist/List"
    assert out["cleared"][0].get("focus_after") == "dwarfmode/Default"
    assert out.get("blocked_by") is None


def test_advance_textviewer_dismiss_is_not_game_over(monkeypatch):
    # The flag is export_region-only: an ordinary dismissable
    # screen (textviewer) clears with game_over False, so a live
    # fort never trips the daemon's clean-stop path.
    import dfagent_harness.dialogs as dialogs

    calls = {"checks": 0}

    def fake_is_blocking(client, *, prev_tick=None):
        calls["checks"] += 1
        if calls["checks"] == 1:
            return {"blocked": True, "focus": "textviewer",
                    "kind": "dismissable", "reason": "announcement",
                    "tick_after": 403300}
        return {"blocked": False, "focus": "dwarfmode/Default",
                "tick_after": 403300}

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


def test_advance_dismiss_pending_verification(monkeypatch):
    # VG-36c: a dismiss that marks the screen but leaves it still
    # up (removed None — the expected case, the game never ran)
    # returns ok False with dismiss_pending True, NOT a failure:
    # the caller lets the game run and verifies next tick. The
    # tick the check read rides along for the next baseline.
    import dfagent_harness.dialogs as dialogs

    def fake_is_blocking(client, *, prev_tick=None):
        return {"blocked": True, "focus": "textviewer",
                "kind": "dismissable", "reason": "announcement",
                "tick_after": 403300}

    def fake_dismiss(client):
        return {"focus_before": "textviewer",
                "focus_after": "textviewer",
                "dismissed": True, "removed": None, "screen": "vs"}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "dismiss_current", fake_dismiss)
    out = advance(None)
    assert out.get("ok") is False
    assert out.get("dismiss_pending") is True
    assert out.get("blocked_by") == "textviewer"
    assert out.get("game_over") is False
    assert out.get("tick") == 403300
    assert out["cleared"][0].get("removed") is None
    assert "next tick" in out.get("reason", "")


def test_advance_export_region_dismiss_pending_is_not_game_over(monkeypatch):
    # A pending export_region removal is not a game over yet: the
    # flag waits for the next tick's verification that the screen
    # is actually gone — the daemon must not stop the loop on a
    # screen that is still up.
    import dfagent_harness.dialogs as dialogs

    def fake_is_blocking(client, *, prev_tick=None):
        return {"blocked": True, "focus": "export_region",
                "kind": "dismissable",
                "reason": "game-over region-export prompt",
                "tick_after": 403300}

    def fake_dismiss(client):
        return {"focus_before": "export_region",
                "focus_after": "export_region",
                "dismissed": True, "removed": None, "screen": "vs"}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "dismiss_current", fake_dismiss)
    out = advance(None)
    assert out.get("ok") is False
    assert out.get("dismiss_pending") is True
    assert out.get("blocked_by") == "export_region"
    assert out.get("game_over") is False


def test_advance_carries_tick_on_every_return(monkeypatch):
    # Every advance() return carries "tick" — the freshest tick
    # is_blocking read — so the caller can store it as the next
    # tick's prev_tick baseline. Clock-advancing and refusal
    # paths included.
    import dfagent_harness.dialogs as dialogs

    def fake_is_blocking(client, *, prev_tick=None):
        return {"blocked": False, "focus": "dwarfmode/Default",
                "tick_after": 403301}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    out = advance(None)
    assert out.get("ok") is True
    assert out.get("tick") == 403301

    def fake_blocked(client, *, prev_tick=None):
        return {"blocked": True, "focus": "tradegoods",
                "kind": "unknown",
                "reason": "focus 'tradegoods' is not in the "
                          "dialog allowlist",
                "tick_after": 403302}

    monkeypatch.setattr(dialogs, "is_blocking", fake_blocked)
    out = advance(None)
    assert out.get("ok") is False
    assert out.get("tick") == 403302

# VG-36d (change A): every inner RPC call in is_blocking /
# dismiss_current is step-named, so a TransportError names the exact
# call that hit the dead connection. The stub client below raises
# TransportError at each step in turn; the daemon journals the step
# from the raised AdvanceStepError.

_DEAD = TransportError("connection closed by server while reading "
                       "8 bytes (0 received)")


def _patch_is_blocking(monkeypatch, fail_step, status=None, raw=None,
                       focus="textviewer"):
    """Patch is_blocking's collaborators: everything succeeds except
    ``fail_step`` (one of the is_blocking:* names, or None for the
    happy path). The tick read returns ``status`` (default year 1,
    tick 100 -> absolute tick 403300) or ``raw`` verbatim. Any
    pause-state call or wait raises: VG-36c, is_blocking must never
    unpause, re-pause, or sleep. The fake records the send_space
    the tick read was asked for (VG-42: it must be False)."""
    import time

    import dfagent_harness.actions as actions
    import dfagent_harness.dialogs as dialogs
    import dfagent_harness.read_safety as read_safety

    state = {"reads": 0}

    def fake_focus(client):
        if fail_step == "is_blocking:focus":
            raise _DEAD
        return focus

    def fake_paused_read(client, read_fn, restore=True, send_space=True):
        state["reads"] += 1
        state["send_space"] = send_space
        if fail_step == "is_blocking:tick_after":
            raise _DEAD
        if raw is not None:
            return raw
        return {"status": dict(status) if status is not None
                else {"year": 1, "year_tick": 100}}

    def _no_pause(*args, **kwargs):
        raise AssertionError(
            "is_blocking must never touch the pause state")

    def _no_sleep(seconds):
        raise AssertionError("is_blocking must never wait")

    monkeypatch.setattr(dialogs, "current_focus", fake_focus)
    monkeypatch.setattr(read_safety, "paused_read", fake_paused_read)
    monkeypatch.setattr(actions, "get_paused", _no_pause)
    monkeypatch.setattr(actions, "set_paused", _no_pause)
    monkeypatch.setattr(time, "sleep", _no_sleep)
    return state


def test_is_blocking_names_each_failing_step(monkeypatch):
    # A stub client raises TransportError at each step in turn;
    # the raised error must name that step, and its message must
    # still be the underlying transport error. VG-36c step set:
    # focus + the one tick read (the unpause / re-pause / restore
    # steps are gone with the calls they named).
    steps = ("is_blocking:focus", "is_blocking:tick_after")
    for step in steps:
        _patch_is_blocking(monkeypatch, step)
        try:
            is_blocking(None, prev_tick=403300)
        except AdvanceStepError as exc:
            assert exc.step == step, step
            assert "connection closed" in str(exc)
        else:
            raise AssertionError(f"{step} did not raise")


def test_is_blocking_blocked_via_tick_comparison(monkeypatch):
    # VG-36c (a): the blocked verdict comes from comparing the
    # tick across two planner ticks — ONE paused read, no unpause,
    # no wait, no pause-state call (the _no_pause / _no_sleep
    # patches above would raise if any were made).
    state = _patch_is_blocking(monkeypatch, None)
    out = is_blocking(None, prev_tick=403300)
    assert out["blocked"] is True
    assert out["focus"] == "textviewer"
    assert out["tick_before"] == 403300
    assert out["tick_after"] == 403300
    assert state["reads"] == 1


def test_is_blocking_clock_advanced_is_not_blocked(monkeypatch):
    # The baseline is year 1 tick 0; the read is year 1 tick 100:
    # the clock advanced, so the modal is not blocking it.
    state = _patch_is_blocking(monkeypatch, None)
    out = is_blocking(None, prev_tick=403200)
    assert out["blocked"] is False
    assert out["tick_before"] == 403200
    assert out["tick_after"] == 403300
    assert state["reads"] == 1


def test_is_blocking_no_baseline_assumes_blocked(monkeypatch):
    # First sighting (no baseline): a modal focus is assumed
    # blocked — dismissing on first sighting is safe (content is
    # captured first), acting through a possibly-blocking modal
    # is not.
    state = _patch_is_blocking(monkeypatch, None)
    out = is_blocking(None)
    assert out["blocked"] is True
    assert out["tick_before"] is None
    assert out["tick_after"] == 403300
    assert "first sighting" in out["reason"]
    assert state["reads"] == 1


def test_is_blocking_malformed_prev_tick_table(monkeypatch):
    # Malformed-input table (repo rule, AGENTS.md): prev_tick is
    # a caller-supplied baseline, so every non-int / negative
    # shape reads as "no baseline" (assumed blocked), never a
    # guessed tick — a guessed baseline would fake the verdict.
    bad = ["403300", True, 403300.0, -1, [403300], {"t": 403300},
           None]
    for value in bad:
        _patch_is_blocking(monkeypatch, None)
        out = is_blocking(None, prev_tick=value)
        assert out["blocked"] is True, value
        assert out["tick_before"] is None, value


def test_is_blocking_malformed_status_table(monkeypatch):
    # Malformed-input table: the tick read parses an untrusted Lua
    # status section, so a malformed clock reads as "no tick" —
    # and an unreadable tick cannot prove the clock blocked, so
    # blocked is False (the pre-VG-36c behaviour for an
    # unreadable tick).
    cases = [
        {"year_tick": 100},                 # no year
        {"year": 128, "year_tick": "100"},  # non-int tick
        {"year": True, "year_tick": 100},   # bool year
        {"year": 0, "year_tick": 100},      # year < 1
        {"year": 128, "year_tick": 403200},  # tick out of range
        {"year": 128},                      # no tick
    ]
    for status in cases:
        _patch_is_blocking(monkeypatch, None, status=status)
        out = is_blocking(None, prev_tick=403300)
        assert out["tick_after"] is None, status
        assert out["blocked"] is False, status
    # A missing status dict reads the same way.
    _patch_is_blocking(monkeypatch, None, raw={"status": None})
    out = is_blocking(None, prev_tick=403300)
    assert out["tick_after"] is None
    assert out["blocked"] is False
    # A non-dict collect result reads the same way.
    _patch_is_blocking(monkeypatch, None, raw="garbage")
    out = is_blocking(None, prev_tick=403300)
    assert out["tick_after"] is None
    assert out["blocked"] is False


def test_is_blocking_year_boundary_is_an_advance(monkeypatch):
    # Absolute ticks: (127, 403199) -> 51609599, (128, 0) ->
    # 51609600 — a boundary advance is +1, never a wrap to 0, so
    # a modal straddling New Year is not misread as blocked.
    _patch_is_blocking(monkeypatch, None,
                       status={"year": 128, "year_tick": 0})
    out = is_blocking(None, prev_tick=127 * 403200 + 403199)
    assert out["tick_after"] == 128 * 403200
    assert out["blocked"] is False


def test_is_blocking_non_modal_needs_no_baseline(monkeypatch):
    # A playable screen is not blocking regardless of the tick —
    # and the tick is never read for one (the read is skipped).
    import dfagent_harness.dialogs as dialogs

    state = _patch_is_blocking(monkeypatch, None)
    monkeypatch.setattr(dialogs, "current_focus",
                        lambda client: "dwarfmode/Default")
    out = is_blocking(None, prev_tick=403300)
    assert out["blocked"] is False
    assert state["reads"] == 0


def test_is_blocking_tick_read_passes_send_space_false(monkeypatch):
    # VG-42: the dialog path's tick read must never send Space —
    # is_blocking asks paused_read for send_space=False.
    state = _patch_is_blocking(monkeypatch, None)
    is_blocking(None, prev_tick=403300)
    assert state["send_space"] is False


class _PauseStubClient:
    """Stub DFHackClient with a controllable pause flag: a
    SetPauseState sticks only in the directions listed in
    ``sticks`` ("pause", "unpause"). A PassKeyboardEvent is a
    hard test failure — on the dialog path no keypress may ever
    be sent, so the stub refuses to model one (a toggling stub
    would let a reintroduced Space silently "fix" the flag and
    mask the hole)."""

    def __init__(self, paused=False, sticks=()):
        self.paused = paused
        self.sticks = set(sticks)
        self.calls = []

    def call(self, method, msg, output_cls=None, **kwargs):
        self.calls.append(method)
        if method == "GetPauseState":
            return _StubBool(self.paused), ""
        if method == "SetPauseState":
            if ("pause" if msg.Value else "unpause") in self.sticks:
                self.paused = bool(msg.Value)
            return None, ""
        if method == "PassKeyboardEvent":
            raise AssertionError(
                "Space keypress sent on the dialog path (VG-42)")
        raise AssertionError(f"unexpected RPC {method!r}")


class _StubBool:
    def __init__(self, value):
        self.Value = value


def _patch_is_blocking_real_pause(monkeypatch):
    """is_blocking with the REAL paused_read / set_paused, focus
    textviewer, and a tick read of year 1 tick 100 (absolute
    403300). Returns the read count dict."""
    import dfagent_harness.dialogs as dialogs
    import dfagent_harness.observe as observe

    reads = {"n": 0}

    def fake_collect(client, sections=None):
        reads["n"] += 1
        return {"status": {"year": 1, "year_tick": 100}}

    monkeypatch.setattr(dialogs, "current_focus",
                        lambda client: "textviewer")
    monkeypatch.setattr(observe, "collect", fake_collect)
    return reads


def test_is_blocking_no_space_when_pause_wont_stick(monkeypatch):
    # VG-42 (pause direction): game running, SetPauseState(True)
    # never sticks — is_blocking fails loudly as AdvanceStepError
    # (step is_blocking:tick_after:pause — VG-51 names the phase
    # that died), the tick is never read, and no Space keypress
    # is sent.
    client = _PauseStubClient(paused=False, sticks=())
    reads = _patch_is_blocking_real_pause(monkeypatch)
    try:
        is_blocking(client, prev_tick=403300)
    except AdvanceStepError as exc:
        assert exc.step == "is_blocking:tick_after:pause"
        assert "did not stick" in str(exc)
    else:
        raise AssertionError("unstickable pause did not fail loudly")
    assert reads["n"] == 0
    assert "PassKeyboardEvent" not in client.calls


def test_is_blocking_no_space_when_restore_unpause_wont_stick(monkeypatch):
    # VG-42 (restore direction — the live hole): pause sticks,
    # the tick reads, but the restore unpause will not stick (a
    # force-pause textviewer) — the failure is loud, no Space is
    # sent, and the tick fails instead of dismissing the dialog.
    # VG-51: the step names the restore phase.
    client = _PauseStubClient(paused=False, sticks=("pause",))
    reads = _patch_is_blocking_real_pause(monkeypatch)
    try:
        is_blocking(client, prev_tick=403300)
    except AdvanceStepError as exc:
        assert exc.step == "is_blocking:tick_after:restore"
        assert "did not stick" in str(exc)
    else:
        raise AssertionError("unstickable restore did not fail loudly")
    assert reads["n"] == 1
    assert "PassKeyboardEvent" not in client.calls


def test_is_blocking_happy_path_sends_no_space(monkeypatch):
    # Positive control: when the flag sticks, the dialog path
    # still works end to end (blocked verdict from the tick
    # comparison) and sends no keypress — the fix costs nothing
    # on the healthy path.
    client = _PauseStubClient(paused=False,
                              sticks=("pause", "unpause"))
    reads = _patch_is_blocking_real_pause(monkeypatch)
    out = is_blocking(client, prev_tick=403300)
    assert out["blocked"] is True
    assert out["tick_after"] == 403300
    assert reads["n"] == 1
    assert "PassKeyboardEvent" not in client.calls
    assert client.paused is False, "entry pause state not restored"


class _DismissClient:
    """Stub DFHackClient for dismiss_current: the dismiss Lua
    succeeds (or raises TransportError when fail_lua), marking
    the screen dismissed (or refusing it when dismissed=False)."""

    def __init__(self, fail_lua=False, dismissed=True):
        self.fail_lua = fail_lua
        self.dismissed = dismissed

    def run_lua_json(self, code, timeout=None):
        assert "dfhack.screen.dismiss" in code
        if self.fail_lua:
            raise _DEAD
        return {"vs": "viewscreen_textviewerst",
                "is_dismissed": self.dismissed}


def _patch_dismiss(monkeypatch, fail_step, focus_after="textviewer"):
    """Patch dismiss_current's collaborators: everything succeeds
    except ``fail_step`` (one of the dismiss:* names, or None for
    the happy path). The focus re-read still shows the textviewer
    by default — the game never ran, so the removal is pending —
    unless ``focus_after`` says the screen is already gone. Any
    pause-state call or wait raises: VG-36c, dismiss_current must
    never unpause or sleep."""
    import time

    import dfagent_harness.actions as actions
    import dfagent_harness.dialogs as dialogs

    state = {"focus_calls": 0}

    def fake_focus(client):
        state["focus_calls"] += 1
        if fail_step == "dismiss:focus_before" \
                and state["focus_calls"] == 1:
            raise _DEAD
        if fail_step == "dismiss:focus_after" \
                and state["focus_calls"] == 2:
            raise _DEAD
        return ("textviewer" if state["focus_calls"] == 1
                else focus_after)

    def fake_read_textviewer(client):
        if fail_step == "dismiss:read_textviewer":
            raise _DEAD
        return {"ok": True, "title": "t", "text": "x"}

    def _no_pause(*args, **kwargs):
        raise AssertionError(
            "dismiss_current must never touch the pause state")

    def _no_sleep(seconds):
        raise AssertionError("dismiss_current must never wait")

    monkeypatch.setattr(dialogs, "current_focus", fake_focus)
    monkeypatch.setattr(dialogs, "read_textviewer", fake_read_textviewer)
    monkeypatch.setattr(actions, "get_paused", _no_pause)
    monkeypatch.setattr(actions, "set_paused", _no_pause)
    monkeypatch.setattr(time, "sleep", _no_sleep)
    return state


def test_dismiss_current_names_each_failing_step(monkeypatch):
    # Every dismiss step except the best-effort textviewer capture
    # raises AdvanceStepError naming the step. VG-36c step set:
    # focus_before + dismiss_lua + focus_after (the pause_state /
    # unpause / repause steps are gone with the calls they named).
    steps = ("dismiss:focus_before", "dismiss:dismiss_lua",
             "dismiss:focus_after")
    for step in steps:
        _patch_dismiss(monkeypatch, step)
        client = _DismissClient(
            fail_lua=(step == "dismiss:dismiss_lua"))
        try:
            dismiss_current(client)
        except AdvanceStepError as exc:
            assert exc.step == step, step
            assert "connection closed" in str(exc)
        else:
            raise AssertionError(f"{step} did not raise")


def test_dismiss_read_textviewer_failure_is_best_effort(monkeypatch):
    # A dead connection on the textviewer capture does NOT kill the
    # dismiss (VG-14 best-effort semantics are preserved) — but the
    # step IS recorded in the capture-failure reason, and the
    # dismiss still proceeds. VG-36c: the screen is still up at
    # the re-read (the game never ran), so removal is pending —
    # not a failure, and not claimed as removed.
    _patch_dismiss(monkeypatch, "dismiss:read_textviewer")
    audit = dismiss_current(_DismissClient())
    assert audit["dismissed"] is True
    assert audit["removed"] is None
    assert audit["focus_after"] == "textviewer"
    assert audit["textviewer"]["ok"] is False
    assert "dismiss:read_textviewer" in audit["textviewer"]["reason"]
    assert "connection closed" in audit["textviewer"]["reason"]


def test_dismiss_current_happy_path_unaffected(monkeypatch):
    # The wrapping changes nothing when nothing fails — except
    # VG-36c: the removal is pending (the screen is still up at
    # the re-read), and no pause call or wait happens (the
    # _no_pause / _no_sleep patches above would raise).
    state = _patch_dismiss(monkeypatch, None)
    audit = dismiss_current(_DismissClient())
    assert audit["dismissed"] is True
    assert audit["removed"] is None
    assert audit["focus_before"] == "textviewer"
    assert audit["focus_after"] == "textviewer"
    assert audit["textviewer"]["ok"] is True
    assert state["focus_calls"] == 2


def test_dismiss_current_removed_when_focus_already_changed(monkeypatch):
    # When the re-read already shows another screen, the removal
    # IS verified synchronously (removed True) — the pending
    # state is only for a screen that is still up.
    _patch_dismiss(monkeypatch, None, focus_after="dwarfmode/Default")
    audit = dismiss_current(_DismissClient())
    assert audit["dismissed"] is True
    assert audit["removed"] is True
    assert audit["focus_after"] == "dwarfmode/Default"


def test_dismiss_current_refused_is_not_pending(monkeypatch):
    # A dismiss the screen refuses (is_dismissed False) is a
    # failure (removed False), not a pending verification.
    _patch_dismiss(monkeypatch, None)
    audit = dismiss_current(_DismissClient(dismissed=False))
    assert audit["dismissed"] is False
    assert audit["removed"] is False


def test_dismiss_current_refuses_non_dismissable_screens(monkeypatch):
    # Live scratch 2026-12-14 (vg49-lp26-claim-mood): a direct
    # dismiss_current on the playable dwarfmode screen dismissed
    # viewscreen_dwarfmodest itself and DF died on the next
    # unpause — three scratch deaths misattributed to memory
    # pressure. dismiss_current must refuse anything
    # classify_focus does not call dismissable, running no Lua.
    import dfagent_harness.dialogs as dialogs

    class _NoLuaClient:
        def run_lua_json(self, code, timeout=None):
            raise AssertionError(
                "dismiss Lua must not run for a refused screen")

    for focus, kind in (("dwarfmode/Default", "non_modal"),
                        ("title", "non_modal"),
                        ("topicmeeting", "undismissable"),
                        ("some_unknown_screen", "unknown"),
                        (None, "unknown")):
        monkeypatch.setattr(dialogs, "current_focus",
                            lambda client, f=focus: f)
        audit = dismiss_current(_NoLuaClient())
        assert audit["dismissed"] is False, focus
        assert audit["removed"] is False, focus
        assert audit["refused"] is True, focus
        assert audit["kind"] == kind, focus
        assert audit["focus_before"] == focus
        assert "refusing to dismiss" in audit["reason"]


def test_journal_detail_renders_pending_removal():
    # VG-36c: a dismissed screen whose removal is pending reads
    # as pending in the journal line, not as removed=None.
    detail = journal_detail({"focus": "textviewer",
                             "focus_after": "textviewer",
                             "dismissed": True, "removed": None})
    assert "pending (verified next tick)" in detail
    assert "removed=None" not in detail
    # True / False still render as themselves.
    assert "removed=True" in journal_detail(
        {"focus": "textviewer", "focus_after": "dwarfmode/Default",
         "dismissed": True, "removed": True})
    assert "removed=False" in journal_detail(
        {"focus": "textviewer", "focus_after": "textviewer",
         "dismissed": False, "removed": False})


def test_advance_propagates_step_error_unchanged(monkeypatch):
    # advance() lets the step-named error through as-is (never
    # double-wrapped): the daemon reads exc.step off the same
    # object is_blocking raised.
    import dfagent_harness.dialogs as dialogs

    err = AdvanceStepError("is_blocking:tick_after", _DEAD)

    def fake_is_blocking(client, *, prev_tick=None):
        raise err

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    try:
        advance(None)
    except AdvanceStepError as exc:
        assert exc is err
        assert exc.step == "is_blocking:tick_after"
    else:
        raise AssertionError("advance swallowed the step error")


def test_guarded_passes_step_error_through(monkeypatch):
    # _guarded never double-wraps an AdvanceStepError raised by a
    # nested call (e.g. set_paused failing inside paused_read).
    import dfagent_harness.dialogs as dialogs

    inner = AdvanceStepError("is_blocking:tick_before", _DEAD)

    def boom():
        raise inner

    try:
        dialogs._guarded("is_blocking:tick_before", boom)
    except AdvanceStepError as exc:
        assert exc is inner
    else:
        raise AssertionError("_guarded swallowed the error")


# -- VG-43: held-textviewer capture --------------------------------------
# The kill-switch path never dismisses, so the LP-17 capture in
# dismiss_current never runs. capture_held_textviewer is the
# read-only half, and textviewer_capture_detail is the journal
# line for it. The capture text is untrusted input (Lua JSON):
# the malformed-input table below is the repo rule for any
# function parsing it.

def test_capture_held_textviewer_reads_textviewer(monkeypatch):
    import dfagent_harness.dialogs as dialogs

    seen = {}

    def fake_read(client):
        seen["client"] = client
        return {"ok": True, "title": "  Withered  ",
                "page_filename": "data/announcement/end3",
                "text": "The fortress has fallen.",
                "line_count": 1, "static_page": True}

    monkeypatch.setattr(dialogs, "read_textviewer", fake_read)
    capture = capture_held_textviewer("client", "textviewer")
    assert capture["ok"] is True
    assert seen["client"] == "client"
    detail = textviewer_capture_detail(capture)
    assert "Withered" in detail
    assert "data/announcement/end3" in detail
    assert "The fortress has fallen." in detail
    assert "static data/announcement page" in detail


def test_capture_held_textviewer_non_textviewer_reads_reason():
    # A non-textviewer focus never touches the game: the capture
    # is ok False + reason, and the detail carries the reason.
    capture = capture_held_textviewer("client", "export_region")
    assert capture["ok"] is False
    assert "not a textviewer" in capture["reason"]
    assert "export_region" in capture["reason"]
    detail = textviewer_capture_detail(capture)
    assert "capture failed" in detail
    assert "not a textviewer" in detail
    # A malformed focus degrades the same way, never raises.
    capture = capture_held_textviewer("client", None)
    assert capture["ok"] is False
    assert "not a textviewer" in capture["reason"]


def test_capture_held_textviewer_failure_is_best_effort(monkeypatch):
    import dfagent_harness.dialogs as dialogs

    def boom(client):
        raise TransportError("DF died mid-read")

    monkeypatch.setattr(dialogs, "read_textviewer", boom)
    capture = capture_held_textviewer("client", "textviewer")
    assert capture["ok"] is False
    assert "capture failed" in capture["reason"]
    detail = textviewer_capture_detail(capture)
    assert "capture failed" in detail


def test_textviewer_capture_detail_malformed_inputs():
    # Malformed-input table: every row must degrade to a string,
    # never raise, and never echo an absurd length unbounded.
    cases = [
        # (capture, must-contain, must-not-contain)
        (None, "unreadable", None),
        ("not a dict", "unreadable", None),
        (42, "unreadable", None),
        ({"ok": False}, "capture failed", None),
        ({"ok": False, "reason": 123}, "capture failed", None),
        ({"ok": False, "reason": None, "error": None},
         "unknown reason", None),
        ({"ok": False, "reason": "x" * 600},
         "… (truncated)", "x" * 600),
        ({"ok": True}, "title='?'", None),
        ({"ok": True, "title": 7, "page_filename": ["end3"],
          "text": 99}, "title='?'", None),
        ({"ok": True, "title": "T", "page_filename": "p",
          "text": "y" * 2500}, "… (truncated)", "y" * 2500),
        ({"ok": True, "title": "T", "page_filename": "p",
          "text": "short", "static_page": "yes"},
         "text: 'short'", "static data/announcement page"),
        ({"ok": True, "title": "T", "page_filename": "p",
          "text": "short", "static_page": True},
         "static data/announcement page", None),
    ]
    for capture, must, must_not in cases:
        detail = textviewer_capture_detail(capture)
        assert isinstance(detail, str), capture
        assert must in detail, (capture, detail)
        if must_not is not None:
            assert must_not not in detail, (capture, detail)


def test_journal_detail_reuses_capture_detail():
    # The refactor keeps journal_detail byte-identical for a good
    # capture (title/page/text/static) and for a failed one
    # (plain dismiss line, no capture half).
    audit = {"focus": "textviewer",
             "focus_after": "dwarfmode/Default",
             "dismissed": True, "removed": True,
             "textviewer": {"ok": True, "title": "  Withered  ",
                            "page_filename": "data/announcement/end3",
                            "text": "The fortress has fallen.",
                            "line_count": 1, "static_page": True}}
    detail = journal_detail(audit)
    assert detail.startswith(
        "textviewer -> dwarfmode/Default (dismissed=True, "
        "removed=True); ")
    assert "textviewer title='  Withered  '" in detail
    assert "page=data/announcement/end3" in detail
    assert "The fortress has fallen." in detail
    assert "static data/announcement page" in detail
    audit["textviewer"] = {"ok": False, "reason": "no screen"}
    assert journal_detail(audit) == (
        "textviewer -> dwarfmode/Default (dismissed=True, "
        "removed=True)")
    assert journal_detail("not a dict") == (
        "dialog dismissed (unreadable audit)")


# VG-50: a DFHack menu focus (dfhack/lua/hotkeys/menu, live
# 2026-12-01) stranded the loop — the focus read as "no fort" while
# the world was loaded. The menu classifies as its own kind, is
# blocked regardless of tick movement (it throttles the sim without
# freezing it), and is dismissed via the proven screen.dismiss path
# with no text capture. textviewer/export_region keep their VG-43
# capture-then-dismiss handling.

def test_classify_dfhack_menu():
    kind, dismissable, reason = classify_focus(
        "dfhack/lua/hotkeys/menu")
    assert kind == "dfhack_menu"
    assert dismissable is True
    assert "no text" in reason or "no game text" in reason
    # Sub-screens inherit the parent's classification (prefix match).
    kind, dismissable, _ = classify_focus("dfhack/lua/hotkeys/menu/x")
    assert kind == "dfhack_menu"
    assert dismissable is True
    # The load_screen overlay is NOT a menu — it stays refused.
    kind, dismissable, _ = classify_focus("dfhack/lua/load_screen")
    assert kind == "unknown"
    assert dismissable is False
    # The bare dfhack/lua focus (no trailing slash) is not a menu.
    kind, dismissable, _ = classify_focus("dfhack/lua")
    assert kind == "unknown"
    assert dismissable is False
    # Focus strings are lowercase; case matters.
    kind, dismissable, _ = classify_focus("DFHACK/LUA/HOTKEYS/MENU")
    assert kind == "unknown"
    assert dismissable is False


def test_is_blocking_dfhack_menu_blocked_despite_advancing_tick(
        monkeypatch):
    # VG-50: the menu throttles the sim (~244 ticks/min live vs
    # ~1900-3000 normal) but does not freeze it, so the tick
    # comparison can read "advancing" while the menu is still up.
    # The planner must never act through a menu: a dfhack_menu
    # focus is blocked regardless of tick movement. Baseline
    # 403300 (year 1, tick 100); this read is year 1, tick 200
    # (absolute 403400) — an advance, and still blocked.
    _patch_is_blocking(monkeypatch, None,
                       status={"year": 1, "year_tick": 200},
                       focus="dfhack/lua/hotkeys/menu")
    out = is_blocking(None, prev_tick=403300)
    assert out["kind"] == "dfhack_menu"
    assert out["dismissable"] is True
    assert out["tick_after"] == 403400
    assert out["blocked"] is True


def test_advance_dismisses_dfhack_menu(monkeypatch):
    # VG-50: advance() dismisses a blocking DFHack menu via the
    # proven screen.dismiss path (dismiss_current), and the next
    # round sees the map view — ok True, game_over False (a menu
    # is not a fall).
    import dfagent_harness.dialogs as dialogs

    calls = {"dismiss": 0, "checks": 0}

    def fake_is_blocking(client, *, prev_tick=None):
        calls["checks"] += 1
        if calls["checks"] == 1:
            return {"blocked": True,
                    "focus": "dfhack/lua/hotkeys/menu",
                    "kind": "dfhack_menu",
                    "reason": "DFHack menu", "tick_after": 403300}
        return {"blocked": False, "focus": "dwarfmode/Default",
                "tick_after": 403300}

    def fake_dismiss(client):
        calls["dismiss"] += 1
        return {"focus_before": "dfhack/lua/hotkeys/menu",
                "focus_after": "dwarfmode/Default",
                "dismissed": True, "removed": True, "screen": "vs"}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "dismiss_current", fake_dismiss)
    out = advance(None)
    assert out.get("ok") is True
    assert calls["dismiss"] == 1
    assert out.get("game_over") is False
    assert out["cleared"][0].get("focus") == "dfhack/lua/hotkeys/menu"
    assert out["cleared"][0].get("focus_after") == "dwarfmode/Default"
    assert out.get("blocked_by") is None


def test_advance_dfhack_menu_dismiss_pending(monkeypatch):
    # VG-50: the expected case — the menu is marked dismissed but
    # still up at the re-read (the game never ran), so advance()
    # returns dismiss_pending, not a failure and not a game over.
    import dfagent_harness.dialogs as dialogs

    def fake_is_blocking(client, *, prev_tick=None):
        return {"blocked": True, "focus": "dfhack/lua/hotkeys/menu",
                "kind": "dfhack_menu", "reason": "DFHack menu",
                "tick_after": 403300}

    def fake_dismiss(client):
        return {"focus_before": "dfhack/lua/hotkeys/menu",
                "focus_after": "dfhack/lua/hotkeys/menu",
                "dismissed": True, "removed": None, "screen": "vs"}

    monkeypatch.setattr(dialogs, "is_blocking", fake_is_blocking)
    monkeypatch.setattr(dialogs, "dismiss_current", fake_dismiss)
    out = advance(None)
    assert out.get("ok") is False
    assert out.get("dismiss_pending") is True
    assert out.get("blocked_by") == "dfhack/lua/hotkeys/menu"
    assert out.get("game_over") is False
    assert out.get("tick") == 403300


class _MenuDismissClient:
    """Stub DFHackClient for dismiss_current on a menu focus:
    routes the focus probe and the dismiss Lua, and FAILS if any
    other Lua runs — read_textviewer must never run on a menu."""

    def __init__(self):
        self.codes = []

    def run_lua_json(self, code, timeout=None):
        self.codes.append(code)
        if "dfhack.screen.dismiss" in code:
            return {"vs": "viewscreen_hotkeys_menu",
                    "is_dismissed": True}
        if "getCurFocus" in code:
            return {"ok": True, "focus": "dfhack/lua/hotkeys/menu"}
        raise AssertionError(
            f"unexpected Lua call on a menu dismiss: {code[:80]!r}")


def test_dismiss_current_menu_sends_no_capture():
    # VG-50: the real dismiss_current on a DFHack menu sends only
    # the dismiss Lua — no textviewer capture runs (there is no
    # game text to preserve). The audit carries no "textviewer"
    # key, and the removal is pending (the screen is still up at
    # the re-read — the game never ran).
    client = _MenuDismissClient()
    audit = dismiss_current(client)
    assert audit["dismissed"] is True
    assert audit["removed"] is None
    assert audit["focus_before"] == "dfhack/lua/hotkeys/menu"
    assert audit["focus_after"] == "dfhack/lua/hotkeys/menu"
    assert "textviewer" not in audit
    assert all("read_textviewer" not in code for code in client.codes)
    assert any("dfhack.screen.dismiss" in code
               for code in client.codes)


def test_advance_vg43_screens_keep_capture_path():
    # (c) textviewer/export_region still take the VG-43 path: they
    # classify as dismissable dialogs, never dfhack_menu, so
    # advance() routes them through dismiss_current with the
    # textviewer capture (VG-14) — and export_region still flags
    # game_over. The dismiss itself is pinned by the existing
    # export_region/textviewer advance tests; this pins the
    # routing that keeps them out of the menu path.
    assert classify_focus("textviewer")[0] == "dismissable"
    assert classify_focus("textviewer")[1] is True
    assert classify_focus("export_region")[0] == "dismissable"
    assert classify_focus("export_region")[1] is True
    assert classify_focus("textviewer")[0] != "dfhack_menu"
    assert classify_focus("export_region")[0] != "dfhack_menu"


# -- VG-51: game-over classification + phase-named tick read ----------

def test_is_game_over_textviewer_table():
    # Only a positively identified fall page is game-over. A
    # combat-report popup (no page_filename, report text) is not;
    # a failed or malformed capture is not — an unidentified
    # screen is never ignored, it goes through the engage path.
    cases = [
        ({"ok": True, "title": "  Withered  ",
          "page_filename": "data/announcement/end3",
          "text": "The fortress has fallen.", "static_page": True},
         True),
        ({"ok": True, "title": "Withered", "page_filename": None,
          "text": "The fortress has fallen."}, True),
        ({"ok": True, "title": "", "page_filename":
          "data/announcement/end3", "text": ""}, True),
        ({"ok": True,
          "title": "Combat Report",
          "page_filename": None,
          "text": "Dastot Thimshurushat, Ghostly Brewer batters "
                  "Logem Uzolònul, expedition leader."}, False),
        ({"ok": True, "title": "Help", "page_filename": None,
          "text": "Press ? for help."}, False),
        ({"ok": False, "reason": "capture failed: boom"}, False),
        ({"ok": False, "title": "Withered",
          "page_filename": "data/announcement/end3"}, False),
        (None, False),
        ("not a dict", False),
        (123, False),
        ({"ok": True, "title": 123,
          "page_filename": 456}, False),
        ({"ok": True, "title": "withered",
          "page_filename": None}, False),
        ({"ok": True, "title": "Withered ",
          "page_filename": None}, True),
        ({}, False),
    ]
    for capture, want in cases:
        assert is_game_over_textviewer(capture) is want, capture


def test_is_report_textviewer_table():
    # Only a positively identified non-game-over screen is a
    # report popup. A game-over capture is not; a failed or
    # malformed capture is not; and an ok-but-content-free
    # capture (no title/page/text) is not — the Lua field reads
    # fail silently to nil, so such a capture identifies
    # nothing and the gate must engage instead of ignoring it.
    cases = [
        ({"ok": True, "title": "Combat Report",
          "page_filename": None,
          "text": "Dastot Thimshurushat, Ghostly Brewer batters "
                  "Logem Uzolònul, expedition leader."}, True),
        ({"ok": True, "title": "Help", "page_filename": None,
          "text": "Press ? for help."}, True),
        ({"ok": True, "title": "Combat Report",
          "page_filename": None, "text": ""}, True),
        ({"ok": True, "title": None, "page_filename": None,
          "text": "Some report text."}, True),
        ({"ok": True, "title": None,
          "page_filename": "data/help/help", "text": ""}, True),
        ({"ok": True, "title": "  Withered  ",
          "page_filename": "data/announcement/end3",
          "text": "The fortress has fallen.", "static_page": True},
         False),
        ({"ok": True, "title": "Withered", "page_filename": None,
          "text": "The fortress has fallen."}, False),
        ({"ok": False, "reason": "capture failed: boom"}, False),
        ({"ok": True, "title": None, "page_filename": None,
          "text": "", "line_count": 0, "static_page": False},
         False),
        ({"ok": True, "title": "", "page_filename": None,
          "text": ""}, False),
        (None, False),
        ("not a dict", False),
        (123, False),
        ({"ok": True, "title": 123, "page_filename": 456,
          "text": 789}, False),
        ({}, False),
    ]
    for capture, want in cases:
        assert is_report_textviewer(capture) is want, capture


def test_textviewer_gate_decision_table():
    # VG-51 follow-up: the gate's decision for one textviewer
    # sighting, as (capture, capture_error, game_tick, baseline)
    # -> (decision, reason-substring). Every engage branch names
    # its inputs; the ignore branch needs a positively identified
    # report AND a VALID baseline the poller tick moved past. A
    # first sighting (or a malformed baseline) is no evidence of
    # advancement and engages: the S2 stall (2026-12-06) was the
    # baseline aging out between multi-minute ticks, so every
    # sighting read baseline=none and the held textviewer froze
    # the fort indefinitely.
    report = {"ok": True, "title": "Combat Report",
              "page_filename": None,
              "text": "Dastot Thimshurushat, Ghostly Brewer "
                      "batters Logem Uzolònul, expedition leader."}
    gameover = {"ok": True, "title": "  Withered  ",
                "page_filename": "data/announcement/end3",
                "text": "The fortress has fallen.",
                "static_page": True}
    failed = {"ok": False,
              "reason": ("current screen is not a textviewer: "
                         "viewscreen_dwarfmodest")}
    failed_error_only = {"ok": False, "error": "lua boom"}
    failed_bare = {"ok": False}
    degenerate = {"ok": True, "title": None, "page_filename": None,
                  "text": "", "line_count": 0, "static_page": False}
    cases = [
        # (capture, error, tick, baseline, decision, reason-substr)
        (report, None, 100, None, "engage", "first sighting"),
        (report, None, 100, None, "engage", "poller_tick=100"),
        (report, None, 110, 100, "ignore", "baseline=100"),
        (report, None, 100, 100, "engage", "clock stalled"),
        (report, None, 100, 100, "engage", "baseline=100"),
        (report, None, 100, 100, "engage", "poller_tick=100"),
        (report, None, 90, 100, "engage", "clock stalled"),
        (report, None, 100, "x", "engage", "first sighting"),
        (report, None, 100, True, "engage", "first sighting"),
        (gameover, None, 100, None, "engage", "game-over screen"),
        (gameover, None, 100, None, "engage", "Withered"),
        (gameover, None, 100, None, "engage", "end3"),
        (failed, None, 100, None, "engage", "capture failed"),
        (failed, None, 100, None, "engage", "not a textviewer"),
        (failed_error_only, None, 100, None, "engage",
         "capture failed: lua boom"),
        (failed_bare, None, 100, None, "engage",
         "capture failed: unknown reason"),
        (degenerate, None, 100, None, "engage",
         "capture unidentified"),
        (report, None, None, None, "engage", "stale poller tick"),
        (report, None, True, None, "engage", "stale poller tick"),
        (report, None, "100", None, "engage", "stale poller tick"),
        (report, RuntimeError("boom"), 100, None, "engage",
         "capture raised: boom"),
        (None, None, 100, None, "engage", "non-dict capture"),
        ("not a dict", None, 100, None, "engage", "non-dict capture"),
    ]
    for capture, err, tick, base, want, substr in cases:
        got, reason = textviewer_gate_decision(
            capture, err, tick, base)
        assert got == want, (capture, err, tick, base, got, reason)
        assert substr in reason, reason
    # A raised capture with a long message truncates at 200 chars.
    _, reason = textviewer_gate_decision(
        report, RuntimeError("x" * 250), 100, None)
    assert "… (truncated)" in reason
    assert "x" * 200 in reason
    assert "x" * 201 not in reason


# -- VG-51 follow-up (item 3): capture failure modes ----------------

def _capture_client(result=None, exc=None):
    """Stand-in DFHackClient for capture_held_textviewer: returns
    a canned Lua result verbatim (or raises). Records the code
    sent, so a test can prove the real Lua helper ran."""

    class _CaptureClient:
        def __init__(self):
            self.codes = []

        def run_lua_json(self, code, timeout=None):
            self.codes.append(code)
            if exc is not None:
                raise exc
            return result

    return _CaptureClient()


def test_capture_rpc_failure_returns_ok_false_with_reason():
    # The connection dies between the focus probe and the
    # capture: the probe succeeded, the Lua call raises.
    client = _capture_client(exc=TransportError(
        "connection closed by server while reading 8 bytes "
        "(0 received)"))
    out = capture_held_textviewer(client, "textviewer")
    assert out["ok"] is False
    assert "capture failed" in out["reason"]
    assert "connection closed" in out["reason"]
    assert client.codes, "the Lua helper must have been attempted"


def test_capture_non_dict_lua_return_is_a_failure():
    client = _capture_client(result=["not", "a", "dict"])
    out = capture_held_textviewer(client, "textviewer")
    assert out == {"ok": False,
                   "reason": "textviewer read returned non-dict"}


def test_capture_screen_changed_after_probe_is_a_failure():
    # The popup closed (or another screen took over) between
    # the probe and the capture: the Lua read names the
    # screen it actually found, and the gate engages on it.
    client = _capture_client(result={
        "ok": False,
        "reason": ("current screen is not a textviewer: "
                   "viewscreen_dwarfmodest")})
    out = capture_held_textviewer(client, "textviewer")
    assert out["ok"] is False
    assert "not a textviewer" in out["reason"]
    assert "viewscreen_dwarfmodest" in out["reason"]


def test_capture_no_viewscreen_is_a_failure():
    client = _capture_client(result={
        "ok": False, "reason": "no current viewscreen"})
    out = capture_held_textviewer(client, "textviewer")
    assert out["ok"] is False
    assert "no current viewscreen" in out["reason"]


def test_capture_lua_pcall_error_carries_the_error_field():
    client = _capture_client(result={
        "ok": False, "error": "lua boom"})
    out = capture_held_textviewer(client, "textviewer")
    assert out["ok"] is False
    assert out.get("error") == "lua boom"


def test_capture_non_textviewer_focus_never_touches_the_game():
    client = _capture_client(result={"ok": True, "text": "x"})
    out = capture_held_textviewer(client, "dwarfmode/Default")
    assert out["ok"] is False
    assert "is not a textviewer" in out["reason"]
    assert client.codes == []


def test_capture_degenerate_ok_capture_is_content_free():
    # Every Lua field read failed silently (dfh_try -> nil):
    # the capture is ok True but carries no title, page, or
    # text — it identifies nothing. The gate must not ignore
    # it (see test_textviewer_gate_decision_table); the
    # capture itself is honest about being empty.
    client = _capture_client(result={
        "ok": True, "title": None, "page_filename": None,
        "text": "", "line_count": 0, "static_page": False})
    out = capture_held_textviewer(client, "textviewer")
    assert out["ok"] is True
    assert out["text"] == ""
    assert out["title"] is None
    assert is_report_textviewer(out) is False


def test_capture_malformed_lua_fields_sanitize_never_raise():
    client = _capture_client(result={
        "ok": True, "title": 123, "page_filename": 456,
        "text": 789, "line_count": True, "static_page": "yes"})
    out = capture_held_textviewer(client, "textviewer")
    assert out["ok"] is True
    assert out["title"] is None
    assert out["page_filename"] is None
    assert out["text"] == ""
    assert out["line_count"] == 0
    assert out["static_page"] is False


def test_capture_report_carries_the_text():
    # Positive control: a combat-report textviewer returns
    # its text, and the real Lua helper was sent (it names
    # the viewscreen type it reads).
    client = _capture_client(result={
        "ok": True, "title": "Combat Report",
        "page_filename": None,
        "text": "Dastot Thimshurushat, Ghostly Brewer batters "
                "Logem Uzolònul, expedition leader.",
        "line_count": 1, "static_page": False})
    out = capture_held_textviewer(client, "textviewer")
    assert out["ok"] is True
    assert "batters Logem" in out["text"]
    assert out["line_count"] == 1
    assert "viewscreen_textviewerst" in client.codes[0]
    assert is_report_textviewer(out) is True


class _PhaseStubClient:
    """Stub DFHackClient for VG-51 phase naming: GetPauseState
    raises TransportError on the Nth call (die_on_get), SetPauseState
    raises it when die_on_set, otherwise behaves like
    _PauseStubClient. The GetPauseState count matters because
    set_paused verifies with a re-read: in is_blocking the calls
    run entry get (#1), set-pause verify (#2), restore compare
    (#3), restore verify (#4). Each death raises a FRESH error:
    paused_read stamps the phase ON the exception, so a shared
    instance would carry a stale tag into the next test."""

    def __init__(self, *, paused=False, sticks=(), die_on_get=None,
                 die_on_set=False):
        self.paused = paused
        self.sticks = set(sticks)
        self._gets = 0
        self.die_on_get = die_on_get
        self.die_on_set = die_on_set
        self.calls = []

    def call(self, method, msg, output_cls=None, **kwargs):
        self.calls.append(method)
        if method == "GetPauseState":
            self._gets += 1
            if self.die_on_get is not None \
                    and self._gets == self.die_on_get:
                raise TransportError(
                    "connection closed by server while reading "
                    "8 bytes (0 received)")
            return _StubBool(self.paused), ""
        if method == "SetPauseState":
            if self.die_on_set:
                raise TransportError(
                    "connection closed by server while reading "
                    "8 bytes (0 received)")
            if ("pause" if msg.Value else "unpause") in self.sticks:
                self.paused = bool(msg.Value)
            return None, ""
        if method == "PassKeyboardEvent":
            raise AssertionError(
                "Space keypress sent on the dialog path (VG-42)")
        raise AssertionError(f"unexpected RPC {method!r}")


def _expect_phase_step(monkeypatch, client, step):
    reads = _patch_is_blocking_real_pause(monkeypatch)
    try:
        is_blocking(client, prev_tick=403300)
    except AdvanceStepError as exc:
        assert exc.step == step, exc.step
        assert "connection closed" in str(exc)
    else:
        raise AssertionError(f"{step} did not raise")
    assert "PassKeyboardEvent" not in client.calls
    return reads


def test_is_blocking_step_names_entry_phase(monkeypatch):
    # The connection dies on the very first get_paused — the
    # server was already gone before the advance touched
    # anything (the VG-51 canary: DF exiting, not the probe).
    _expect_phase_step(monkeypatch,
                       _PhaseStubClient(die_on_get=1),
                       "is_blocking:tick_after:entry")


def test_is_blocking_step_names_pause_phase(monkeypatch):
    # The SetPauseState write itself dies (raw TransportError,
    # not a verification _Fail) — the pause phase is named.
    _expect_phase_step(monkeypatch,
                       _PhaseStubClient(die_on_set=True),
                       "is_blocking:tick_after:pause")


def test_is_blocking_step_names_read_phase(monkeypatch):
    # Pause sticks, the tick read itself dies.
    import dfagent_harness.dialogs as dialogs
    import dfagent_harness.observe as observe

    client = _PhaseStubClient(paused=False,
                              sticks=("pause", "unpause"))
    monkeypatch.setattr(dialogs, "current_focus",
                        lambda client: "textviewer")

    def dying_collect(client, sections=None):
        raise TransportError(
            "connection closed by server while reading "
            "8 bytes (0 received)")

    monkeypatch.setattr(observe, "collect", dying_collect)
    try:
        is_blocking(client, prev_tick=403300)
    except AdvanceStepError as exc:
        assert exc.step == "is_blocking:tick_after:read", exc.step
        assert "connection closed" in str(exc)
    else:
        raise AssertionError("read phase did not raise")
    assert "PassKeyboardEvent" not in client.calls


def test_is_blocking_step_names_restore_phase(monkeypatch):
    # Pause sticks, the tick reads, the restore's comparison
    # get_paused dies (Get #3: entry #1, set-verify #2).
    reads = _expect_phase_step(
        monkeypatch,
        _PhaseStubClient(paused=False, sticks=("pause",),
                         die_on_get=3),
        "is_blocking:tick_after:restore")
    assert reads["n"] == 1


def test_status_tick_reads_year_tick_from_collect_shape(monkeypatch):
    # Repro for the liaison tick-check misread: the status-only
    # collect shape carries year_tick, never a "tick" key, so the
    # track loaders' (status).get("tick") read was always None and
    # their clock-movement check never fired. The shared read
    # must yield the absolute tick from that exact shape.
    import dfagent_harness.dialogs as dialogs
    from dfagent_harness.clock import TICKS_PER_YEAR

    status = {"year": 239, "year_tick": 218900,
              "date": "239-07-18", "paused": True,
              "season": "Autumn", "focus": "dwarfmode/Default"}
    # The old read, on this exact shape, is None — that is the bug.
    assert status.get("tick") is None
    monkeypatch.setattr(
        "dfagent_harness.read_safety.paused_read",
        lambda client, fn, **kw: fn())
    monkeypatch.setattr(
        "dfagent_harness.observe.collect",
        lambda client, **kw: {"status": status})
    assert dialogs._read_status_tick(None) == (
        239 * TICKS_PER_YEAR + 218900)


def test_status_tick_malformed_collect_is_none(monkeypatch):
    # A missing clock, a malformed clock, or a failed collect
    # reads as None — never a raise, never a guessed tick.
    import dfagent_harness.dialogs as dialogs

    monkeypatch.setattr(
        "dfagent_harness.read_safety.paused_read",
        lambda client, fn, **kw: fn())

    def no_clock(client, **kw):
        return {"status": {"year": 239, "date": "239-07-18"}}

    monkeypatch.setattr("dfagent_harness.observe.collect", no_clock)
    assert dialogs._read_status_tick(None) is None

    def failing(client, **kw):
        raise TransportError("connection closed")

    monkeypatch.setattr("dfagent_harness.observe.collect", failing)
    assert dialogs._read_status_tick(None) is None


def _fake_clear(monkeypatch, ticks, advances):
    # Wire clear_liaison_meeting's collaborators: canned advance
    # results and canned tick reads, a recording set_paused, and
    # no settle sleep. Returns (pause_calls, advance_prevs).
    import dfagent_harness.actions as actions
    import dfagent_harness.dialogs as dialogs

    tick_iter = iter(ticks)
    monkeypatch.setattr(
        dialogs, "_read_status_tick", lambda client: next(tick_iter))
    advance_prevs = []

    def fake_advance(client, *, max_rounds=5, prev_tick=None):
        advance_prevs.append(prev_tick)
        assert max_rounds == 5
        return advances.pop(0)

    monkeypatch.setattr(dialogs, "advance", fake_advance)
    pause_calls = []
    monkeypatch.setattr(
        actions, "set_paused",
        lambda client, paused, **kw: pause_calls.append(paused))
    return pause_calls, advance_prevs


def test_clear_liaison_meeting_returns_absolute_tick(monkeypatch):
    # The clock moves between two reads: the clear verifies, the
    # game is re-paused, and the returned tick is the absolute
    # tick — the liaison check's answer for the year_tick shape.
    import dfagent_harness.dialogs as dialogs
    from dfagent_harness.clock import TICKS_PER_YEAR

    t1 = 239 * TICKS_PER_YEAR + 218900
    t2 = t1 + 50
    pause_calls, advance_prevs = _fake_clear(
        monkeypatch, [t1, t2],
        [{"ok": False, "blocked_by": "topicmeeting",
          "cleared": [{"focus": "topicmeeting"}]},
         {"ok": True, "blocked_by": None, "cleared": []}])
    ok, tick, log = dialogs.clear_liaison_meeting(
        None, settle_seconds=0)
    assert ok is True
    assert tick == t2
    assert [r["round"] for r in log] == [1, 2]
    assert log[1]["tick"] == t2
    # Unpaused for the rounds, re-paused on success; the second
    # round's baseline is the first round's (absolute) tick.
    assert pause_calls == [False, True]
    assert advance_prevs == [None, t1]


def test_clear_liaison_meeting_frozen_clock_returns_false(monkeypatch):
    # The clock never moves: five rounds, no verification, the
    # game is still re-paused, and the last read tick is returned
    # so the caller can say what it saw.
    import dfagent_harness.dialogs as dialogs
    from dfagent_harness.clock import TICKS_PER_YEAR

    frozen = 239 * TICKS_PER_YEAR + 218900
    pause_calls, _ = _fake_clear(
        monkeypatch, [frozen] * 5,
        [{"ok": False, "blocked_by": "topicmeeting", "cleared": []}]
        * 5)
    ok, tick, log = dialogs.clear_liaison_meeting(
        None, settle_seconds=0)
    assert ok is False
    assert tick == frozen
    assert len(log) == 5
    assert pause_calls == [False, True]


def test_clear_liaison_meeting_year_boundary_counts(monkeypatch):
    # A year boundary between two reads is a +1 advance on the
    # absolute clock, never a wrap to 0: a naive year_tick rename
    # would read this as the clock going backwards and never
    # verify the clear.
    import dfagent_harness.dialogs as dialogs
    from dfagent_harness.clock import TICKS_PER_YEAR

    before = 239 * TICKS_PER_YEAR + 403199
    after = 240 * TICKS_PER_YEAR + 5
    pause_calls, _ = _fake_clear(
        monkeypatch, [before, after],
        [{"ok": False, "blocked_by": "topicmeeting", "cleared": []},
         {"ok": True, "blocked_by": None, "cleared": []}])
    ok, tick, log = dialogs.clear_liaison_meeting(
        None, settle_seconds=0)
    assert ok is True
    assert tick == after
    assert pause_calls == [False, True]

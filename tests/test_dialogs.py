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
    classify_focus,
    dismiss_current,
    is_blocking,
    resolve_topicmeeting,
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

# VG-36d (change A): every inner RPC call in is_blocking /
# dismiss_current is step-named, so a TransportError names the exact
# call that hit the dead connection. The stub client below raises
# TransportError at each step in turn; the daemon journals the step
# from the raised AdvanceStepError.

_DEAD = TransportError("connection closed by server while reading "
                       "8 bytes (0 received)")


def _patch_is_blocking(monkeypatch, fail_step):
    """Patch is_blocking's collaborators: everything succeeds except
    ``fail_step`` (one of the is_blocking:* names, or None for the
    happy path). The game is paused on entry except for the restore
    step, which needs an unpaused entry (the restore only runs when
    the game was not paused)."""
    import time

    import dfagent_harness.actions as actions
    import dfagent_harness.dialogs as dialogs
    import dfagent_harness.read_safety as read_safety

    state = {"reads": 0, "sets": []}
    was_paused = fail_step != "is_blocking:restore"

    def fake_focus(client):
        if fail_step == "is_blocking:focus":
            raise _DEAD
        return "textviewer"

    def fake_get_paused(client):
        if fail_step == "is_blocking:pause_state":
            raise _DEAD
        return was_paused

    def fake_paused_read(client, read_fn, restore=True):
        state["reads"] += 1
        step = ("is_blocking:tick_before" if state["reads"] == 1
                else "is_blocking:tick_after")
        if fail_step == step:
            raise _DEAD
        return {"status": {"year_tick": 100}}

    def fake_set_paused(client, paused):
        state["sets"].append(paused)
        if paused is False and len(state["sets"]) == 1:
            step = "is_blocking:unpause"
        elif paused is True:
            step = "is_blocking:repause"
        else:
            step = "is_blocking:restore"
        if fail_step == step:
            raise _DEAD
        return paused

    monkeypatch.setattr(dialogs, "current_focus", fake_focus)
    monkeypatch.setattr(actions, "get_paused", fake_get_paused)
    monkeypatch.setattr(actions, "set_paused", fake_set_paused)
    monkeypatch.setattr(read_safety, "paused_read", fake_paused_read)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    return state


def test_is_blocking_names_each_failing_step(monkeypatch):
    # A stub client raises TransportError at each step in turn;
    # the raised error must name that step, and its message must
    # still be the underlying transport error.
    steps = ("is_blocking:focus", "is_blocking:pause_state",
             "is_blocking:tick_before", "is_blocking:unpause",
             "is_blocking:repause", "is_blocking:tick_after",
             "is_blocking:restore")
    for step in steps:
        _patch_is_blocking(monkeypatch, step)
        try:
            is_blocking(None, wait_s=0)
        except AdvanceStepError as exc:
            assert exc.step == step, step
            assert "connection closed" in str(exc)
        else:
            raise AssertionError(f"{step} did not raise")


def test_is_blocking_happy_path_unaffected(monkeypatch):
    # The wrapping changes nothing when nothing fails: a paused
    # textviewer with a still clock is blocking, with both ticks
    # read and the pause state restored.
    state = _patch_is_blocking(monkeypatch, None)
    out = is_blocking(None, wait_s=0)
    assert out["blocked"] is True
    assert out["focus"] == "textviewer"
    assert out["tick_before"] == 100
    assert out["tick_after"] == 100
    assert state["sets"] == [False, True]


class _DismissClient:
    """Stub DFHackClient for dismiss_current: the dismiss Lua
    succeeds (or raises TransportError when fail_lua)."""

    def __init__(self, fail_lua=False):
        self.fail_lua = fail_lua

    def run_lua_json(self, code, timeout=None):
        assert "dfhack.screen.dismiss" in code
        if self.fail_lua:
            raise _DEAD
        return {"vs": "viewscreen_textviewerst", "is_dismissed": True}


def _patch_dismiss(monkeypatch, fail_step):
    """Patch dismiss_current's collaborators: everything succeeds
    except ``fail_step`` (one of the dismiss:* names, or None for
    the happy path). Focus reads return textviewer, then
    dwarfmode/Default — except the focus steps, which raise."""
    import time

    import dfagent_harness.actions as actions
    import dfagent_harness.dialogs as dialogs

    state = {"focus_calls": 0, "sets": []}

    def fake_focus(client):
        state["focus_calls"] += 1
        if fail_step == "dismiss:focus_before" \
                and state["focus_calls"] == 1:
            raise _DEAD
        if fail_step == "dismiss:focus_after" \
                and state["focus_calls"] == 2:
            raise _DEAD
        return ("textviewer" if state["focus_calls"] == 1
                else "dwarfmode/Default")

    def fake_read_textviewer(client):
        if fail_step == "dismiss:read_textviewer":
            raise _DEAD
        return {"ok": True, "title": "t", "text": "x"}

    def fake_get_paused(client):
        if fail_step == "dismiss:pause_state":
            raise _DEAD
        return True

    def fake_set_paused(client, paused):
        state["sets"].append(paused)
        step = ("dismiss:unpause" if paused is False
                else "dismiss:repause")
        if fail_step == step:
            raise _DEAD
        return paused

    monkeypatch.setattr(dialogs, "current_focus", fake_focus)
    monkeypatch.setattr(dialogs, "read_textviewer", fake_read_textviewer)
    monkeypatch.setattr(actions, "get_paused", fake_get_paused)
    monkeypatch.setattr(actions, "set_paused", fake_set_paused)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    return state


def test_dismiss_current_names_each_failing_step(monkeypatch):
    # Every dismiss step except the best-effort textviewer capture
    # raises AdvanceStepError naming the step.
    steps = ("dismiss:focus_before", "dismiss:dismiss_lua",
             "dismiss:pause_state", "dismiss:unpause",
             "dismiss:repause", "dismiss:focus_after")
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
    # dismiss still proceeds.
    _patch_dismiss(monkeypatch, "dismiss:read_textviewer")
    audit = dismiss_current(_DismissClient())
    assert audit["dismissed"] is True
    assert audit["removed"] is True
    assert audit["textviewer"]["ok"] is False
    assert "dismiss:read_textviewer" in audit["textviewer"]["reason"]
    assert "connection closed" in audit["textviewer"]["reason"]


def test_dismiss_current_happy_path_unaffected(monkeypatch):
    # The wrapping changes nothing when nothing fails.
    state = _patch_dismiss(monkeypatch, None)
    audit = dismiss_current(_DismissClient())
    assert audit["dismissed"] is True
    assert audit["removed"] is True
    assert audit["focus_before"] == "textviewer"
    assert audit["focus_after"] == "dwarfmode/Default"
    assert audit["textviewer"]["ok"] is True
    assert state["sets"] == [False, True]


def test_advance_propagates_step_error_unchanged(monkeypatch):
    # advance() lets the step-named error through as-is (never
    # double-wrapped): the daemon reads exc.step off the same
    # object is_blocking raised.
    import dfagent_harness.dialogs as dialogs

    err = AdvanceStepError("is_blocking:tick_after", _DEAD)

    def fake_is_blocking(client, wait_s=2.0):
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

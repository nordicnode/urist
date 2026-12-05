"""Offline tests for the announcement-popup module (LP-17).

The live incident (2026-11-29, coordinator log): a world-event
announcement popup ("The hamlet of Metfevries ... Press Enter to
close window.") force-paused the fort for ~1.5 h while the daemon
logged 70 "pause flag did not stick" errors; one Enter via RFR
PassKeyboardEvent cleared it and the unpause stuck. Live proof
for THIS module is the coordinator's (see
docs/integrations/INTEGRATION-lp17-announcement-popup.md) — these tests prove the
pure logic: the stuck-unpause counter, the capture parser, and
above all the capture-then-dismiss ORDERING.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.announcement_popup import (  # noqa: E402
    ENTER_SYM,
    MAX_BOX_FAILED_ATTEMPTS,
    MAX_DISMISS_ATTEMPTS,
    STALE_ANNOUNCEMENT_MIN_AGE_TICKS,
    STUCK_UNPAUSE_THRESHOLD,
    AnnouncementPopupDetector,
    BoxPopupDetector,
    StuckUnpauseCounter,
    extract_box_popups,
    extract_newest_announcement,
    newest_announcement_age,
    newest_announcement_is_stale,
    read_popups,
    parse_game_date,
    reports_have_no_announcement,
    resolve_box_popup,
    resolve_popup,
    space_recovery_guard,
    verify_box_cleared,
    verify_cleared,
)
from dfhack_rpc.proto import CoreProtocol_pb2 as core  # noqa: E402
from dfhack_rpc.proto import RemoteFortressReader_pb2 as rfr  # noqa: E402

METFEVRIES = (
    "The hamlet of Metfevries, a half day's travel to the northeast, "
    "has been conquered and now looks to your thriving economy for "
    "its future prosperity. Press Enter to close window."
)


def _reports(*texts, year=125, time_=1000):
    """A reports-section dict with one announcement per text."""
    return {
        "announcements": [
            {"text": t, "year": year, "time": time_ + i}
            for i, t in enumerate(texts)
        ],
        "announcement_count": len(texts),
    }


# -- fake game ------------------------------------------------------------

class FakeClient:
    """A DFHack client with a force-pausing announcement popup.

    ``popup_up=True`` simulates the live incident: SetPauseState
    (False) does not stick while the popup is up. An Enter
    (sym 13) closes the popup when ``enter_closes`` is True; when
    False the popup ignores it (the failed-dismissal case).
    Every key event and every record-callback call is logged in
    ``order`` so tests can prove capture happened before dismissal.

    ``box_popups`` simulates the BOX shape instead (2026-12-04,
    artifact box): a queue of popup texts in
    ``world.status.popups``. A box does NOT force-pause —
    SetPauseState(False) sticks while one is up and the clock
    runs on behind it — so a box client has ``popup_up=False``
    and an Enter pops the queue head (when ``enter_closes``).
    """

    def __init__(self, reports, *, popup_up=True, enter_closes=True,
                 box_popups=None):
        self.reports = reports
        self.popup_up = popup_up
        self.enter_closes = enter_closes
        self.popups = [{"text": t, "color": 7, "bright": False}
                       for t in (box_popups or [])]
        self.paused = True
        self.keys: list[tuple[int, int, int]] = []
        self.order: list[str] = []

    def get_version(self):
        return {"dwarf_fortress_version": "0.47.05",
                "dfhack_version": "0.47.05-r8"}

    def reset(self):
        return None

    def run_lua_json(self, code, timeout=None):
        if "world.status.popups" in code:
            return {"ok": True, "popups": self.popups,
                    "count": len(self.popups)}
        if "world.status.announcements" in code:
            return {"ok": True, "section": "reports",
                    "reports": self.reports}
        if "getCurFocus" in code:
            return {"ok": True, "focus": "dwarfmode/Default"}
        raise AssertionError(f"unexpected Lua: {code[:80]!r}")

    def call(self, method, request, response_cls=None, **_kw):
        if method == "GetPauseState":
            return rfr.SingleBool(Value=self.paused), ""
        if method == "SetPauseState":
            # The popup force-pauses: unpause does not stick.
            if self.popup_up and request.Value is False:
                self.paused = True
            else:
                self.paused = bool(request.Value)
            return core.EmptyMessage(), ""
        if method == "PassKeyboardEvent":
            self.keys.append((request.sym, request.type, request.state))
            if request.sym == ENTER_SYM and request.type == 2:
                self.order.append("enter")
                if self.popup_up and self.enter_closes:
                    self.popup_up = False
                # The box queue drains one Enter per box, head first.
                if self.popups and self.enter_closes:
                    self.popups.pop(0)
            return core.EmptyMessage(), ""
        raise AssertionError(f"unexpected RPC: {method}")


def _recorder(client):
    """A record callback that logs its call order; returns (fn, calls)."""
    calls: list[dict] = []

    def record(rec):
        calls.append(rec)
        client.order.append("record")

    return record, calls


# -- stuck-unpause counter -------------------------------------------------

def test_counter_trips_at_threshold_not_before():
    counter = StuckUnpauseCounter()
    assert STUCK_UNPAUSE_THRESHOLD == 3
    assert counter.note_failure() is False
    assert counter.note_failure() is False
    assert counter.count == 2
    assert counter.tripped is False
    # Third consecutive failure: a popup is suspected.
    assert counter.note_failure() is True
    assert counter.tripped is True
    # Further failures stay tripped (the live incident ran to 70).
    assert counter.note_failure() is True
    assert counter.count == 4


def test_counter_resets_on_success():
    counter = StuckUnpauseCounter()
    counter.note_failure()
    counter.note_failure()
    counter.note_success()
    assert counter.count == 0
    assert counter.tripped is False
    # Two failures after a success are not a trip (reload flake:
    # at most two consecutive failures, absorbed by set_paused).
    assert counter.note_failure() is False
    assert counter.note_failure() is False


def test_counter_rejects_bad_threshold():
    for bad in (0, -1, "3", 2.5, True, None):
        with pytest.raises(ValueError):
            StuckUnpauseCounter(threshold=bad)


# -- capture parser: malformed-input table ---------------------------------

MALFORMED_REPORTS = [
    (None, "not an object"),
    ("reports", "not an object"),
    (42, "not an object"),
    ([], "not an object"),
    ({}, "no announcements list"),
    ({"announcements": "nope"}, "no announcements list"),
    ({"announcements": None}, "no announcements list"),
    ({"announcements": []}, "no announcement with text"),
    ({"announcements": [{"text": ""}]}, "no announcement with text"),
    ({"announcements": [{"text": "   "}]}, "no announcement with text"),
    ({"announcements": [{"text": None}]}, "no announcement with text"),
    ({"announcements": [{"text": 42}]}, "no announcement with text"),
    ({"announcements": [None, "junk", 7]}, "no announcement with text"),
    ({"announcements": [{"year": 125}]}, "no announcement with text"),
    # Non-dict entries are skipped, not fatal — but if none are
    # usable there is still nothing to capture.
    ({"announcements": [None, {"text": ""}]}, "no announcement with text"),
]


@pytest.mark.parametrize("reports,reason", MALFORMED_REPORTS)
def test_extract_malformed_reports(reports, reason):
    out = extract_newest_announcement(reports)
    assert out["ok"] is False
    assert reason in out["reason"]
    assert out.get("record") is None


def test_extract_carries_announcement_type():
    reports = {"announcements": [
        {"text": "It has started raining.", "year": 125, "time": 1001,
         "announcement_type": "WEATHER_BECOMES_RAIN"},
    ], "announcement_count": 1}
    out = extract_newest_announcement(reports)
    assert out["ok"] is True
    assert out["record"]["announcement_type"] == "WEATHER_BECOMES_RAIN"
    assert out["record"]["text"] == "It has started raining."


def test_extract_coerces_bad_announcement_type_to_none():
    # A number (the raw ``type`` field), a blank — not a type name.
    for bad in (292, "", "   ", True):
        reports = {"announcements": [
            {"text": "It has started raining.", "year": 125,
             "time": 1001, "announcement_type": bad},
        ], "announcement_count": 1}
        out = extract_newest_announcement(reports)
        assert out["ok"] is True
        assert out["record"]["announcement_type"] is None


def test_extract_newest_is_last_entry_verbatim():
    out = extract_newest_announcement(
        _reports("Older announcement.", METFEVRIES))
    assert out["ok"] is True
    rec = out["record"]
    assert rec["text"] == METFEVRIES
    assert rec["year"] == 125
    assert rec["time"] == 1001
    assert rec["announcement_count"] == 2
    assert rec["source"] == "dfhack-announcements"
    assert rec["key"] == f"125|1001|{METFEVRIES}"


def test_extract_skips_unusable_entries_and_keeps_newest():
    reports = {"announcements": [
        {"text": "good one", "year": 125, "time": 5},
        None,
        {"text": ""},
        {"text": 9},
        {"text": METFEVRIES, "year": 125, "time": 6},
    ], "announcement_count": 5}
    out = extract_newest_announcement(reports)
    assert out["ok"] is True
    assert out["record"]["text"] == METFEVRIES


def test_extract_coerces_bad_year_time_count_to_none():
    reports = {"announcements": [
        {"text": METFEVRIES, "year": "125", "time": True},
    ], "announcement_count": "many"}
    out = extract_newest_announcement(reports)
    assert out["ok"] is True
    assert out["record"]["year"] is None
    assert out["record"]["time"] is None
    assert out["record"]["announcement_count"] is None


# -- verify -----------------------------------------------------------------

def test_verify_cleared_false_while_popup_up():
    client = FakeClient(_reports(METFEVRIES))
    out = verify_cleared(client)
    assert out["cleared"] is False
    assert out["focus"] == "dwarfmode/Default"
    assert out["unpause_sticks"] is False
    assert "did not stick" in out["reason"]
    # The failed check sent no key: verification never dismisses.
    assert client.keys == []


def test_verify_cleared_true_after_popup_gone():
    client = FakeClient(_reports(METFEVRIES), popup_up=False)
    out = verify_cleared(client)
    assert out["cleared"] is True
    assert out["unpause_sticks"] is True
    assert client.keys == []
    # The game is re-paused afterwards (daemon pause discipline).
    assert client.paused is True


# -- resolve: ordering is the test ------------------------------------------

def test_resolve_records_before_dismissal():
    client = FakeClient(_reports(METFEVRIES))
    record, calls = _recorder(client)
    out = resolve_popup(client, record)
    assert out["ok"] is True
    assert out["attempts"] == 1
    assert out["already_recorded"] is False
    assert len(calls) == 1
    assert calls[0]["text"] == METFEVRIES
    # THE ordering proof: the record call precedes the first Enter
    # in the shared call log. Reverse this order and the test fails.
    assert client.order == ["record", "enter"]
    assert out["record"]["text"] == METFEVRIES
    assert client.popup_up is False
    assert client.paused is True  # re-paused after verification


def test_resolve_record_failure_sends_no_enter():
    client = FakeClient(_reports(METFEVRIES))

    def failing_record(_rec):
        raise RuntimeError("journal is down")

    out = resolve_popup(client, failing_record)
    assert out["ok"] is False
    assert out["attempts"] == 0
    assert "could not record" in out["reason"]
    # No event data is ever silently discarded: the popup was NOT
    # dismissed, so its text is still there to capture next tick.
    assert client.keys == []
    assert client.popup_up is True


def test_resolve_no_capture_sends_no_enter():
    client = FakeClient({"announcements": [], "announcement_count": 0})
    record, calls = _recorder(client)
    out = resolve_popup(client, record)
    assert out["ok"] is False
    assert out["attempts"] == 0
    assert "no announcement" in out["reason"]
    assert calls == []
    assert client.keys == []


def test_resolve_read_failure_sends_no_enter():
    client = FakeClient(_reports(METFEVRIES))

    def failing_collect(_client):
        raise RuntimeError("RPC dropped")

    record, calls = _recorder(client)
    out = resolve_popup(client, record, collect_fn=failing_collect)
    assert out["ok"] is False
    assert out["attempts"] == 0
    assert "could not read announcements" in out["reason"]
    assert calls == []
    assert client.keys == []


def test_resolve_failed_dismissal_is_loud_and_capped():
    client = FakeClient(_reports(METFEVRIES), enter_closes=False)
    record, calls = _recorder(client)
    out = resolve_popup(client, record)
    assert out["ok"] is False
    assert out["attempts"] == MAX_DISMISS_ATTEMPTS == 3
    assert "did not clear" in out["reason"]
    assert "escalating" in out["reason"]
    # The text WAS recorded before the failed attempts — it is not
    # lost with the stuck popup.
    assert len(calls) == 1
    assert calls[0]["text"] == METFEVRIES
    assert client.popup_up is True
    # Exactly 3 Enters (down events), never an unbounded retry loop.
    downs = [k for k in client.keys if k[1] == 2]
    assert len(downs) == 3
    assert all(sym == ENTER_SYM for sym, _, _ in downs)


def test_resolve_retry_skips_re_record_but_retries_enter():
    client = FakeClient(_reports(METFEVRIES), enter_closes=False)
    record, calls = _recorder(client)
    detector = AnnouncementPopupDetector()
    first = resolve_popup(client, record, detector=detector)
    assert first["ok"] is False
    assert len(calls) == 1
    # The popup is still up on the next tick: the retry dismisses
    # again but does NOT record the same announcement twice (the
    # diary feed must not get a duplicate).
    second = resolve_popup(client, record, detector=detector)
    assert second["ok"] is False
    assert second["already_recorded"] is True
    assert len(calls) == 1
    downs = [k for k in client.keys if k[1] == 2]
    assert len(downs) == 2 * MAX_DISMISS_ATTEMPTS


def test_resolve_uses_collect_fn_seam():
    client = FakeClient(_reports("ignored"))
    record, calls = _recorder(client)
    out = resolve_popup(
        client, record,
        collect_fn=lambda _c: _reports(METFEVRIES))
    assert out["ok"] is True
    assert calls[0]["text"] == METFEVRIES


def test_detector_counter_and_capture_share_state():
    detector = AnnouncementPopupDetector()
    assert detector.note_unpause_failure() is False
    assert detector.note_unpause_failure() is False
    assert detector.note_unpause_failure() is True
    detector.note_unpause_success()
    assert detector.counter.count == 0


# -- VG-46: reports-have-no-announcement predicate --------------------------

# Malformed input is "not provably empty" (False): a failed or
# partial reports read must never green-light a Space keypress —
# a modal could be up but unreadable. Only a present list with
# no text-bearing entry counts as empty.
VG46_EMPTY_REPORTS = [
    # Genuinely empty: the live flake shape (0 reports, 0
    # announcements) — Space is safe, no popup can be up.
    ({"announcements": [], "announcement_count": 0}, True),
    ({"announcements": []}, True),
    # Text-free entries only: nothing capturable, nothing to
    # dismiss — still empty for the Space guard.
    ({"announcements": [{"text": ""}]}, True),
    ({"announcements": [{"text": "   "}]}, True),
    ({"announcements": [{"text": None}]}, True),
    ({"announcements": [None, "junk", 7]}, True),
    ({"announcements": [{"year": 125}]}, True),
    # Any text-bearing entry blocks the retry, even a stale one:
    # a popup may be up for it.
    ({"announcements": [{"text": METFEVRIES}]}, False),
    (_reports("Older announcement."), False),
    ({"announcements": [{"text": ""}, {"text": METFEVRIES}]}, False),
    # Malformed: not provably empty — fail safe, no Space.
    (None, False),
    ("reports", False),
    (42, False),
    ([], False),
    ({}, False),
    ({"announcements": "nope"}, False),
    ({"announcements": None}, False),
    ({"announcement_count": 0}, False),
]


@pytest.mark.parametrize("reports,expected", VG46_EMPTY_REPORTS)
def test_reports_have_no_announcement_table(reports, expected):
    assert reports_have_no_announcement(reports) is expected


# -- VG-46 follow-up: newest-announcement staleness -------------------------

LANGUR = ("Iden Lisatkikrost, Farmer cancels : Interrupted by a "
          "gray langur.")
FARMER = "Iden Lisatkikrost has become a Farmer."

# (reports, now, min_age_ticks, expected). "now" is (year,
# year_tick). Live grounding (journal daemon_events, S2 2026-12-03):
# the langur interruption fired at 333/38539 and was first
# observed at tick 38790 (rows 847/851/855/856, age 251); the
# Farmer announcement fired at 332/116334 and was captured at
# 332/133012 (rows 230/234/238/239, age 16678). In both cases the
# game ran on after the announcement fired, so no popup was up.
# A fresh announcement (age 0) is the true live-popup shape and
# must still block.
VG46_STALE_REPORTS = [
    # Live stale shapes: age far past the margin.
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}],
      "announcement_count": 1}, (333, 38790),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, True),
    ({"announcements": [{"text": FARMER, "year": 332, "time": 116334}],
      "announcement_count": 1}, (332, 133012),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, True),
    # Margin boundary: age == margin blocks, age == margin + 1
    # allows (default margin is STALE_ANNOUNCEMENT_MIN_AGE_TICKS).
    (_reports(METFEVRIES), (125, 1000),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),  # age 0: live popup
    (_reports(METFEVRIES), (125, 1001),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),  # age 1
    (_reports(METFEVRIES), (125, 1010),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),  # age == margin
    (_reports(METFEVRIES), (125, 1011),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, True),  # age == margin + 1
    # A custom margin moves the boundary with it.
    (_reports(METFEVRIES), (125, 1011), 20, False),
    (_reports(METFEVRIES), (125, 1011), 5, True),
    # Year boundary: absolute ticks, never a raw wrap.
    ({"announcements": [{"text": LANGUR, "year": 332, "time": 403190}],
      "announcement_count": 1}, (333, 5),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, True),  # age 15
    ({"announcements": [{"text": LANGUR, "year": 332, "time": 403199}],
      "announcement_count": 1}, (333, 0),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),  # age 1
    # An announcement from the future is not stale — fail safe.
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 39000}],
      "announcement_count": 1}, (333, 38790),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    ({"announcements": [{"text": LANGUR, "year": 334, "time": 100}],
      "announcement_count": 1}, (333, 38790),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    # Text-free trailing entries do not hide a stale newest: the
    # newest TEXT-BEARING entry is what counts.
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539},
                        {"text": ""}, {"text": None}],
      "announcement_count": 3}, (333, 38790),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, True),
    # Malformed: no newest to age — fail safe, never stale.
    ({"announcements": [], "announcement_count": 0}, (333, 38790),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    ({"announcements": [{"text": ""}]}, (333, 38790),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    (None, (333, 38790), STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    ({"announcements": "nope"}, (333, 38790),
     STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    ({"announcements": [{"text": LANGUR, "year": None, "time": 38539}]},
     (333, 38790), STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    ({"announcements": [{"text": LANGUR, "year": 333, "time": "soon"}]},
     (333, 38790), STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    ({"announcements": [{"text": LANGUR, "year": True, "time": 38539}]},
     (333, 38790), STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    ({"announcements": [{"text": LANGUR, "year": 333,
                         "time": 403200}]},
     (333, 38790), STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    # Malformed clock: not an int pair, never stale.
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}]},
     (None, 38790), STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}]},
     ("333", 38790), STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}]},
     (333, True), STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}]},
     (333, 403200), STALE_ANNOUNCEMENT_MIN_AGE_TICKS, False),
    # Invalid margin: fail safe, never stale.
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}]},
     (333, 38790), -1, False),
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}]},
     (333, 38790), "10", False),
]


@pytest.mark.parametrize("reports,now,min_age,expected",
                         VG46_STALE_REPORTS)
def test_newest_announcement_is_stale_table(reports, now, min_age,
                                            expected):
    assert newest_announcement_is_stale(reports, now[0], now[1],
                                        min_age_ticks=min_age) is expected


# VG-46 planner path: the guard's decision log needs the NUMBER,
# not just the stale verdict — the same live shapes as the table
# above, plus the 2026-12-04 tick-218906 shape (a mood claim 6
# ticks old: fresh, so the guard blocked — and the journal must
# be able to say so).
VG46_AGE_REPORTS = [
    # (reports, now, expected age)
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}],
      "announcement_count": 1}, (333, 38790), 251),
    ({"announcements": [{"text": FARMER, "year": 332, "time": 116334}],
      "announcement_count": 1}, (332, 133012), 16678),
    (_reports(METFEVRIES), (125, 1000), 0),
    (_reports(METFEVRIES), (125, 1010), 10),
    (_reports(METFEVRIES), (125, 1011), 11),
    # Year boundary: absolute ticks, never a raw wrap.
    ({"announcements": [{"text": LANGUR, "year": 332, "time": 403190}],
      "announcement_count": 1}, (333, 5), 15),
    # Live 2026-12-04: Kib Rakustzim's mood claim at 334/218900,
    # guard-time clock at most 334/218907 — age 6 or 7, fresh.
    ({"announcements": [
        {"text": "Kib Rakustzim, Carpenter withdraws from society...",
         "year": 334, "time": 218700},
        {"text": "Kib Rakustzim has claimed a Carpenter's Workshop.",
         "year": 334, "time": 218900}],
      "announcement_count": 3}, (334, 218906), 6),
    # No age to establish — None, never a guessed number.
    ({"announcements": [], "announcement_count": 0}, (333, 38790),
     None),
    ({"announcements": [{"text": ""}]}, (333, 38790), None),
    (None, (333, 38790), None),
    ({"announcements": "nope"}, (333, 38790), None),
    ({"announcements": [{"text": LANGUR, "year": None, "time": 38539}]},
     (333, 38790), None),
    ({"announcements": [{"text": LANGUR, "year": 333, "time": "soon"}]},
     (333, 38790), None),
    ({"announcements": [{"text": LANGUR, "year": True, "time": 38539}]},
     (333, 38790), None),
    ({"announcements": [{"text": LANGUR, "year": 333,
                         "time": 403200}]},
     (333, 38790), None),
    # An announcement from the future has no age — fail safe.
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 39000}],
      "announcement_count": 1}, (333, 38790), None),
    ({"announcements": [{"text": LANGUR, "year": 334, "time": 100}],
      "announcement_count": 1}, (333, 38790), None),
    # Malformed clock: no age.
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}]},
     (None, 38790), None),
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}]},
     ("333", 38790), None),
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}]},
     (333, True), None),
    ({"announcements": [{"text": LANGUR, "year": 333, "time": 38539}]},
     (333, 403200), None),
]


@pytest.mark.parametrize("reports,now,expected", VG46_AGE_REPORTS)
def test_newest_announcement_age_table(reports, now, expected):
    assert newest_announcement_age(reports, now[0], now[1]) \
        == expected


# -- box popup (BOX announcements, 2026-12-04) -----------------------------
#
# The third shape: a BOX announcement (MADE_ARTIFACT and kin) is
# shown in a box over dwarfmode with "Press Enter to close
# window". The focus stays dwarfmode/Default and — unlike the
# LP-17 force-pause popup — SetPauseState(False) STICKS while the
# box is up, so neither the dialog gate nor the stuck-unpause
# counter can see it. Live S2 2026-12-04: Kib Rakustzim's artifact
# box sat up ~2 h while decisions kept landing; only a human
# watching the screen could see it. The signal is
# df.global.world.status.popups — one entry per queued box, the
# FULL text in one entry (the reports list splits the same
# announcement into line fragments).

ARTIFACT_BOX = (
    "Kib Rakustzim, Carpenter has created Kánakir Litast Tathtat, "
    "a almond wood hatch cover! He claims it as an heirloom in the "
    "name of the family ancestor Mistûm Worshiphalls. "
    "Press Enter to close window."
)
ARTIFACT_BOX_2 = (
    "Urist McSecond, Mason has created Thakut Lelum, a granite "
    "door! Press Enter to close window."
)


def _box_client(*texts, enter_closes=True):
    """A client with the given box queue up, not force-pausing."""
    return FakeClient(_reports(), popup_up=False,
                      enter_closes=enter_closes, box_popups=list(texts))


# -- box capture parser: malformed-input table ------------------------------

MALFORMED_POPUPS = [
    (None, "not an object"),
    ("popups", "not an object"),
    (42, "not an object"),
    ([], "not an object"),
    ({}, "no popups list"),
    ({"ok": True}, "no popups list"),
    ({"ok": True, "popups": "nope"}, "no popups list"),
    ({"ok": True, "popups": None}, "no popups list"),
    # A failed read names its reason; a bare ok:false names the
    # failure itself (never an empty reason).
    ({"ok": False, "reason": "no world status"}, "no world status"),
    ({"ok": False}, "popups read failed"),
    ({"ok": False, "reason": ""}, "popups read failed"),
    ({"ok": False, "reason": 42}, "popups read failed"),
]


@pytest.mark.parametrize("raw,reason", MALFORMED_POPUPS)
def test_extract_box_popups_malformed(raw, reason):
    out = extract_box_popups(raw)
    assert out["ok"] is False
    assert reason in out["reason"]
    assert out.get("popups") is None


def test_extract_box_popups_empty_list_is_valid():
    # No box up is a valid read, not a failure — the daemon's
    # per-tick check sees this on every quiet tick.
    out = extract_box_popups({"ok": True, "popups": [], "count": 0})
    assert out["ok"] is True
    assert out["popups"] == []


def test_extract_box_popups_skips_unusable_entries():
    out = extract_box_popups({"ok": True, "popups": [
        None, "junk", 7,
        {"text": ""}, {"text": "   "}, {"text": None}, {"text": 42},
        {"text": ARTIFACT_BOX, "color": 7, "bright": False},
        {"text": ARTIFACT_BOX_2, "color": 7, "bright": False},
    ], "count": 9})
    assert out["ok"] is True
    assert [p["text"] for p in out["popups"]] == [
        ARTIFACT_BOX, ARTIFACT_BOX_2]


def test_extract_box_popups_coerces_bad_color_bright_to_none():
    out = extract_box_popups({"ok": True, "popups": [
        {"text": ARTIFACT_BOX, "color": "red", "bright": "yes"},
        {"text": ARTIFACT_BOX_2, "color": True, "bright": 1},
    ], "count": 2})
    assert out["ok"] is True
    assert out["popups"][0] == {
        "text": ARTIFACT_BOX, "color": None, "bright": None}
    assert out["popups"][1] == {
        "text": ARTIFACT_BOX_2, "color": None, "bright": None}


# -- box read + shape ---------------------------------------------------------

def test_read_popups_returns_queue_with_full_text():
    client = _box_client(ARTIFACT_BOX)
    raw = read_popups(client)
    assert raw["ok"] is True
    assert raw["count"] == 1
    # The popups entry carries the FULL text in one entry — the
    # reports list splits the same announcement into fragments,
    # so the popups vector is the box capture source, not reports.
    assert raw["popups"][0]["text"] == ARTIFACT_BOX


def test_box_unpause_sticks_while_box_up():
    # THE shape distinction (proven on scratch 2026-12-04): a box
    # does not refuse SetPauseState(False) — the game runs on
    # behind it — so the LP-17 stuck-unpause counter never trips
    # for a box and VG-46 never runs. A box client is not
    # force-paused, unlike the LP-17 fake above.
    client = _box_client(ARTIFACT_BOX)
    assert client.paused is True
    client.call("SetPauseState",
                rfr.SingleBool(Value=False), core.EmptyMessage)
    assert client.paused is False


# -- box verify ---------------------------------------------------------------

def test_verify_box_cleared_false_while_box_up():
    client = _box_client(ARTIFACT_BOX)
    out = verify_box_cleared(client)
    assert out["cleared"] is False
    assert out["popups"] == 1
    assert "still up" in out["reason"]
    assert client.keys == []


def test_verify_box_cleared_true_when_queue_empty():
    client = _box_client()
    out = verify_box_cleared(client)
    assert out["cleared"] is True
    assert out["popups"] == 0
    assert out["unpause_sticks"] is True
    assert client.keys == []
    assert client.paused is True  # re-paused after the check


def test_verify_box_cleared_read_failure_is_not_cleared():
    client = _box_client()

    def failing_read(_client):
        raise RuntimeError("RPC dropped")

    out = verify_box_cleared(client, read_fn=failing_read)
    assert out["cleared"] is False
    assert out["popups"] is None
    assert "re-read failed" in out["reason"]


# -- box resolve: ordering is the test ----------------------------------------

def test_resolve_box_records_before_dismissal():
    client = _box_client(ARTIFACT_BOX)
    record, calls = _recorder(client)
    out = resolve_box_popup(client, record)
    assert out["ok"] is True
    assert out["attempts"] == 1
    assert out["already_recorded"] is False
    assert out["remaining"] == 0
    assert out["empty"] is False
    assert len(calls) == 1
    assert calls[0]["text"] == ARTIFACT_BOX
    assert calls[0]["source"] == "dfhack-popups"
    assert calls[0]["key"] == ARTIFACT_BOX
    # THE ordering proof: the record call precedes the first Enter
    # in the shared call log. Reverse this order and the test fails.
    assert client.order == ["record", "enter"]
    assert out["record"]["text"] == ARTIFACT_BOX
    assert client.popups == []
    assert client.paused is True  # re-paused after verification


def test_resolve_box_record_failure_sends_no_enter():
    client = _box_client(ARTIFACT_BOX)

    def failing_record(_rec):
        raise RuntimeError("journal is down")

    out = resolve_box_popup(client, failing_record)
    assert out["ok"] is False
    assert out["attempts"] == 0
    assert "could not record" in out["reason"]
    # No event data is ever silently discarded: the box was NOT
    # dismissed, so its text is still there to capture next tick.
    assert client.keys == []
    assert client.popups != []


def test_resolve_box_empty_sends_no_enter():
    client = _box_client()
    record, calls = _recorder(client)
    out = resolve_box_popup(client, record)
    assert out["ok"] is False
    assert out["empty"] is True
    assert out["attempts"] == 0
    assert "no box popup up" in out["reason"]
    assert calls == []
    assert client.keys == []


def test_resolve_box_read_failure_sends_no_enter():
    client = _box_client(ARTIFACT_BOX)
    record, calls = _recorder(client)

    def failing_read(_client):
        raise RuntimeError("RPC dropped")

    out = resolve_box_popup(client, record, read_fn=failing_read)
    assert out["ok"] is False
    assert out["attempts"] == 0
    assert "could not read box popups" in out["reason"]
    assert calls == []
    assert client.keys == []


def test_resolve_box_queue_drains_one_enter_per_box():
    client = _box_client(ARTIFACT_BOX, ARTIFACT_BOX_2)
    record, calls = _recorder(client)
    out = resolve_box_popup(client, record)
    assert out["ok"] is True
    assert out["attempts"] == 2
    assert out["remaining"] == 0
    # One record per DISTINCT text, each before its own Enter —
    # the queue advances one box per Enter, and a head that
    # appears after an Enter is recorded before ITS Enter.
    assert [c["text"] for c in calls] == [ARTIFACT_BOX, ARTIFACT_BOX_2]
    assert client.order == ["record", "enter", "record", "enter"]
    assert client.popups == []


def test_resolve_box_second_head_record_failure_keeps_second_box():
    client = _box_client(ARTIFACT_BOX, ARTIFACT_BOX_2)

    def failing_second_record(rec):
        if rec["text"] == ARTIFACT_BOX_2:
            raise RuntimeError("journal is down")
        client.order.append("record")

    out = resolve_box_popup(client, failing_second_record)
    assert out["ok"] is False
    assert out["attempts"] == 1  # first box dismissed, second held
    assert "could not record" in out["reason"]
    # The first box was dismissed (its Enter was sent after its
    # record); the second was NOT — its text is still up to
    # capture next tick.
    downs = [k for k in client.keys if k[1] == 2]
    assert len(downs) == 1
    assert [p["text"] for p in client.popups] == [ARTIFACT_BOX_2]


def test_resolve_box_failed_dismissal_is_loud_and_capped():
    client = _box_client(ARTIFACT_BOX, enter_closes=False)
    record, calls = _recorder(client)
    out = resolve_box_popup(client, record)
    assert out["ok"] is False
    assert out["attempts"] == MAX_DISMISS_ATTEMPTS == 3
    assert "did not clear" in out["reason"]
    assert "escalating" in out["reason"]
    assert out["remaining"] == 1
    # The text WAS recorded before the failed attempts — it is not
    # lost with the stuck box.
    assert len(calls) == 1
    assert calls[0]["text"] == ARTIFACT_BOX
    assert client.popups != []
    downs = [k for k in client.keys if k[1] == 2]
    assert len(downs) == 3
    assert all(sym == ENTER_SYM for sym, _, _ in downs)


def test_resolve_box_retry_skips_re_record_then_budget_blocks():
    client = _box_client(ARTIFACT_BOX, enter_closes=False)
    record, calls = _recorder(client)
    detector = BoxPopupDetector()
    # One Enter per call: the budget (3) is spent across ticks,
    # and each retry re-sends Enter but does NOT re-record the
    # same box text (the diary feed must not get a duplicate).
    for _ in range(MAX_BOX_FAILED_ATTEMPTS):
        out = resolve_box_popup(client, record, detector=detector,
                                max_attempts=1)
        assert out["ok"] is False
        assert out["attempts"] == 1
    assert len(calls) == 1
    # The fourth call is refused at once: the budget is spent,
    # the box is stuck beyond Enter, a human decides.
    blocked = resolve_box_popup(client, record, detector=detector,
                                max_attempts=1)
    assert blocked["ok"] is False
    assert blocked["attempts"] == 0
    assert blocked["already_recorded"] is True
    assert "budget spent" in blocked["reason"]
    assert len(calls) == 1
    downs = [k for k in client.keys if k[1] == 2]
    assert len(downs) == MAX_BOX_FAILED_ATTEMPTS


def test_resolve_box_capture_only_holds_the_box():
    # Kill-switch path (dialog_advance=false): the text is
    # captured and the box is deliberately left up — no Enter.
    client = _box_client(ARTIFACT_BOX)
    record, calls = _recorder(client)
    out = resolve_box_popup(client, record, capture_only=True)
    assert out["ok"] is True
    assert out["captured_only"] is True
    assert out["attempts"] == 0
    assert out["remaining"] == 1
    assert len(calls) == 1
    assert calls[0]["text"] == ARTIFACT_BOX
    assert client.keys == []
    assert client.popups != []


def test_box_detector_rejects_bad_max():
    for bad in (0, -1, "3", 2.5, True, None):
        with pytest.raises(ValueError):
            BoxPopupDetector(max_failed_attempts=bad)


def test_box_detector_progress_drops_failed_count():
    detector = BoxPopupDetector()
    detector.note_failed_attempt(ARTIFACT_BOX)
    detector.note_failed_attempt(ARTIFACT_BOX)
    assert detector.blocked(ARTIFACT_BOX) is False
    # The text left the top of the queue: its count is gone.
    detector.note_progress(ARTIFACT_BOX)
    assert detector.failed_attempts == {}
    assert detector.blocked(ARTIFACT_BOX) is False
    detector.note_cleared()
    assert detector.failed_attempts == {}


# -- space_recovery_guard (2026-12-05) ------------------------------------
#
# One guard, two callers: the daemon's tick-end Space retry (VG-46) and
# an action wait's burst unpause. The guard exists because an
# in-dwarfmode announcement POPUP force-pauses the game while the focus
# stays dwarfmode/Default — so the focus alone is never proof that a
# Space keypress lands on the map.

def _guard_client(reports=None):
    return FakeClient(reports if reports is not None else [])


def _clock(*now):
    return lambda client: now[0] if now else None


def test_guard_allows_space_with_an_empty_reports_log(monkeypatch):
    monkeypatch.setattr("dfagent_harness.announcement_popup.read_reports",
                        lambda client: {"announcements": [],
                                        "announcement_count": 0})
    out = space_recovery_guard(_guard_client(), read_clock=_clock((333, 38790)))
    assert out["allowed"] is True
    assert out["blocked"] is None
    assert out["focus"] == "dwarfmode/Default"
    assert out["reports_empty"] is True


def test_guard_blocks_a_fresh_announcement(monkeypatch):
    reports = {"announcements": [{"text": "A troll attacks!",
                                  "year": 333, "time": 38539}],
               "announcement_count": 1}
    monkeypatch.setattr("dfagent_harness.announcement_popup.read_reports",
                        lambda client: reports)
    out = space_recovery_guard(_guard_client(), read_clock=_clock((333, 38539)))
    assert out["allowed"] is False
    assert out["blocked"] == "fresh-announcement"
    assert out["newest_age"] == 0


def test_guard_allows_a_stale_newest_announcement(monkeypatch):
    reports = {"announcements": [{"text": "A yak calf has been born.",
                                  "year": 333, "time": 38539}],
               "announcement_count": 1}
    monkeypatch.setattr("dfagent_harness.announcement_popup.read_reports",
                        lambda client: reports)
    out = space_recovery_guard(_guard_client(), read_clock=_clock((333, 38790)))
    assert out["allowed"] is True
    assert out["newest_age"] == 251


def test_guard_blocks_any_focus_but_the_map(monkeypatch):
    monkeypatch.setattr("dfagent_harness.announcement_popup.read_reports",
                        lambda client: {"announcements": []})
    for focus in ("dwarfmode/UnitList", "textviewer", "dfhack/lua/hotkeys/menu",
                  None, ""):
        monkeypatch.setattr("dfagent_harness.dialogs.current_focus",
                            lambda client, f=focus: f)
        out = space_recovery_guard(_guard_client(),
                                   read_clock=_clock((333, 38790)))
        assert out["allowed"] is False, focus
        assert out["blocked"] == "focus", focus


def test_guard_blocks_when_the_focus_probe_fails(monkeypatch):
    def boom(client):
        raise RuntimeError("RPC dropped")

    monkeypatch.setattr("dfagent_harness.dialogs.current_focus", boom)
    out = space_recovery_guard(_guard_client(), read_clock=_clock((333, 38790)))
    assert out["allowed"] is False
    assert out["blocked"] == "focus-read-failed"


def test_guard_blocks_when_the_reports_read_fails(monkeypatch):
    def boom(client):
        raise RuntimeError("RPC dropped")

    monkeypatch.setattr("dfagent_harness.announcement_popup.read_reports", boom)
    out = space_recovery_guard(_guard_client(), read_clock=_clock((333, 38790)))
    assert out["allowed"] is False
    assert out["blocked"] == "reports-read-failed"


def test_guard_blocks_an_unreadable_clock(monkeypatch):
    monkeypatch.setattr(
        "dfagent_harness.announcement_popup.read_reports",
        lambda client: {"announcements": [{"text": "A yak calf.",
                                           "year": 333, "time": 38539}]})
    out = space_recovery_guard(_guard_client(), read_clock=lambda client: None)
    assert out["allowed"] is False
    assert out["blocked"] == "clock-unreadable"


def test_guard_blocks_an_unreadable_newest_entry(monkeypatch):
    monkeypatch.setattr(
        "dfagent_harness.announcement_popup.read_reports",
        lambda client: {"announcements": [{"text": "no clock fields"}]})
    out = space_recovery_guard(_guard_client(), read_clock=_clock((333, 38790)))
    assert out["allowed"] is False
    assert out["blocked"] == "newest-unreadable"


def test_guard_blocks_without_a_client():
    out = space_recovery_guard(None)
    assert out["allowed"] is False
    assert out["blocked"] == "no-client"


def test_parse_game_date_table():
    # The parser for untrusted Lua output (VG-44): only two integers
    # with a year >= 1 and a year_tick inside the year parse.
    assert parse_game_date("129\t223327") == (129, 223327)
    assert parse_game_date("  337 112035\n") == (337, 112035)
    for bad in (None, 129, "", "129", "129 223327 4", "x 5",
                "0 10", "129 -1", "129 403200", "129.5 10", True):
        assert parse_game_date(bad) is None, bad

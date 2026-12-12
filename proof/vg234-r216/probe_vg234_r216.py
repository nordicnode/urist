#!/usr/bin/env python3
"""VG-2/3/4 closure check + R2-16 next-crime leg (scratch only).

RPC 5001 hardcoded (scratch stack :98/5001/8770); never the main
fort (5000). Two legs on the paused clean-base copy, then one
manufactured-crime leg:

1. Valuation: observe.run_item_values_dump -> normalise ->
   to_sell_list_goods -> trading.build_sell_list (daemon
   can_trade filter + unfiltered). Reports material_value
   coverage by type, value_match overall and for plain goods
   (quality 0, no decorations, not artifact), pick/anvil/iron
   rows, weight-0 counts, weight refusals, offered light goods.
2. Justice next crime: baseline collect (0 crimes), sheriff
   appointed by the documented programmatic route
   (ADVANCED_MECHANICS §8: fill vacant SHERIFF row on entity
   601, insert into assignments_by_type[1]), citizens staged
   together (teleport, manufacture), one citizen's stress_level
   set to 500000 (manufacture, same forcing the 2026-12-04
   proof used), game unpaused and polled. On the first new
   crime: pause, collect full state, run justice_event
   (baseline -> after), detect_new_crimes, summarize_case,
   justice_snapshot_lines and build_attention on the after
   state, and re-run justice_event (after -> after) to show
   no re-fire. Announcement auto-pauses are re-unpaused.

Usage: .venv/bin/python proof/vg234-r216/probe_vg234_r216.py OUT.json
"""
from __future__ import annotations

import collections
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import (  # noqa: E402
    actions, attention, justice, observe, trading, valuation)
from dfagent_harness.trade_screen import ELF_BANNED_TOKENS  # noqa: E402

SHERIFF_ID = 5411       # Zulban Rithgemesh, hf 10615 (clean base)
SHERIFF_HF = 10615
ENTITY_ID = 601         # fort site government (leader row proves it)
CANDIDATES = [5409, 5408, 5413, 5407]  # anger propensity 87/71/43/53
POLL_S = 5.0
CANDIDATE_S = 240.0
TOTAL_S = 1200.0


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def valuation_leg(client) -> dict:
    state = observe.collect(
        client, sections=("status", "stocks", "buildings",
                          "caravans"), timeout=120.0)
    t0 = time.monotonic()
    dump = observe.run_item_values_dump(client, timeout=300.0)
    probe_s = round(time.monotonic() - t0, 1)
    assert dump.get("ok"), dump
    records = dump["records"]
    norm = [valuation.normalise_item_record(r) for r in records]
    plain = [n for n in norm if n["quality"] == 0
             and not n.get("decorations") and not n.get("artifact")]
    goods = valuation.to_sell_list_goods(
        records, banned_tokens=ELF_BANNED_TOKENS)
    daemon_goods = [g for g in goods
                    if g.get("can_trade") is not False]
    sell = trading.build_sell_list(state, daemon_goods)
    sell_all = trading.build_sell_list(state, goods)
    named = [n for n in norm if "pick" in n["name"]
             or "anvil" in n["name"]]
    out = {
        "probe_s": probe_s,
        "records": len(records),
        "material_value_nonnull": sum(
            1 for r in records
            if r.get("material_value") is not None),
        "material_value_null_by_type": dict(collections.Counter(
            r["type"] for r in records
            if r.get("material_value") is None)),
        "value_match": dict(collections.Counter(
            str(n["value_match"]) for n in norm)),
        "plain_q0_nodeco": len(plain),
        "plain_value_match": dict(collections.Counter(
            str(n["value_match"]) for n in plain)),
        "false_by_type": dict(collections.Counter(
            n["type"] for n in norm if n["value_match"] is False)),
        "weight_zero_records": sum(
            1 for r in records if r.get("weight") == 0),
        "weight_sources": dict(collections.Counter(
            str(r.get("weight_source")) for r in records)),
        "named_records": [{
            k: n.get(k) for k in (
                "name", "material", "material_value", "base_value",
                "value", "estimated_value", "value_match",
                "weight", "weight_source")} for n in named],
        "named_goods": [{
            k: g.get(k) for k in ("name", "material", "value",
                                  "weight", "count", "can_trade")}
            for g in goods if "pick" in g["name"]
            or "anvil" in g["name"] or "iron" in g["name"]],
        "sell_daemon_summary": sell["summary"],
        "sell_all_summary": sell_all["summary"],
        "weight_refusals_daemon": [
            n["name"] for n in sell["never_sell"]
            if any("weight" in r for r in n["reasons"])],
        "weight_refusals_all": [
            n["name"] for n in sell_all["never_sell"]
            if any("weight" in r for r in n["reasons"])],
        "offered_light_daemon": [
            s["name"] for s in sell["sell"]
            if (s.get("weight") or 99) <= 1],
        "offered_light_all": [
            s["name"] for s in sell_all["sell"]
            if (s.get("weight") or 99) <= 1][:20],
    }
    log(f"valuation: {json.dumps(out, default=str)[:1200]}")
    return out


def collect_justice(client, full: bool = False) -> dict:
    sections = ("status", "justice", "reports")
    if full:
        sections = ("status", "justice", "reports", "units",
                    "buildings", "stocks")
    return observe.collect(client, sections=sections, timeout=120.0)


def appoint_sheriff(client) -> str:
    lua = f"""
local ent = df.global.world.entities.all[{ENTITY_ID}]
assert(ent.id == {ENTITY_ID})
local row = nil
for _, a in ipairs(ent.positions.assignments) do
  if a.position_id == 6 then row = a end
end
assert(row ~= nil and row.histfig == -1, 'sheriff row not vacant')
row.histfig = {SHERIFF_HF}
row.histfig2 = {SHERIFF_HF}
ent.assignments_by_type[1]:insert('#', row)
print('sheriff row', row.id, 'hf', row.histfig,
      'bucket', #ent.assignments_by_type[1])
"""
    return client.run_lua(lua).strip()


def stage(client, candidate: int) -> str:
    lua = f"""
local spots = {{[5407]={{96,94,175}}, [5408]={{98,94,175}},
  [5409]={{96,96,175}}, [5410]={{98,96,175}},
  [5411]={{95,95,175}}, [5412]={{97,95,175}},
  [5413]={{97,93,175}}}}
for _, u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) and spots[u.id] then
    local s = spots[u.id]
    dfhack.units.teleport(u, {{x=s[1], y=s[2], z=s[3]}})
    if u.id == {candidate} then
      u.status.current_soul.personality.stress_level = 500000
    else
      u.status.current_soul.personality.stress_level = 0
    end
    print(u.id, u.pos.x, u.pos.y, u.pos.z,
      u.status.current_soul.personality.stress_level)
  end
end
"""
    return client.run_lua(lua).strip()


def main() -> int:
    out_path = Path(sys.argv[1])
    client = DFHackClient("127.0.0.1", 5001, timeout=300.0)
    result: dict = {}
    paused = actions.get_paused(client)
    tick = client.run_lua(
        "print(df.global.cur_year_tick)").strip()
    log(f"start paused={paused} tick={tick}")
    assert paused is True

    result["valuation"] = valuation_leg(client)

    baseline = collect_justice(client, full=True)
    result["baseline_justice"] = baseline.get("justice")
    result["baseline_status"] = baseline.get("status")
    log(f"baseline justice: {baseline.get('justice')}")
    assert not (baseline.get("justice") or {}).get("crimes")

    result["appoint"] = appoint_sheriff(client)
    log(f"appoint: {result['appoint']}")
    after_appoint = collect_justice(client)
    result["after_appoint_justice"] = after_appoint.get("justice")
    log(f"after appoint: {after_appoint.get('justice')}")

    # Baseline for the event diff is the post-appointment state
    # (0 crimes, sheriff in place) — the "next crime" transition.
    prev = after_appoint
    seen_reports = {a.get("id") for a in
                    (baseline.get("reports") or {})
                    .get("announcements") or []}
    deadline = time.monotonic() + TOTAL_S
    crime_state = None
    attempts = []
    for candidate in CANDIDATES:
        if time.monotonic() > deadline:
            break
        staged = stage(client, candidate)
        log(f"candidate {candidate} staged:\n{staged}")
        attempts.append({"candidate": candidate, "staged": staged})
        cand_deadline = min(deadline,
                            time.monotonic() + CANDIDATE_S)
        actions.set_paused(client, False)
        while time.monotonic() < cand_deadline:
            time.sleep(POLL_S)
            try:
                state = collect_justice(client)
            except Exception as exc:  # noqa: BLE001 - record, retry
                log(f"collect failed: {exc!r}")
                continue
            for ann in (state.get("reports") or {}) \
                    .get("announcements") or []:
                if ann.get("id") not in seen_reports:
                    seen_reports.add(ann.get("id"))
                    log(f"announcement {ann.get('id')} "
                        f"{ann.get('announcement_type')}: "
                        f"{ann.get('text')}")
                    attempts[-1].setdefault(
                        "announcements", []).append(
                        {k: ann.get(k) for k in (
                            "id", "announcement_type", "text",
                            "time")})
            crimes = (state.get("justice") or {}).get("crimes") or []
            if crimes:
                crime_state = state
                log(f"CRIME recorded: {json.dumps(crimes, default=str)}")
                break
            if actions.get_paused(client):
                log("auto-paused, re-unpausing")
                try:
                    actions.set_paused(client, False)
                except Exception as exc:  # noqa: BLE001
                    log(f"re-unpause failed: {exc!r}")
        if crime_state is not None:
            break
        actions.set_paused(client, True)
        log(f"candidate {candidate}: no crime in "
            f"{CANDIDATE_S:.0f}s")
    result["attempts"] = attempts

    actions.set_paused(client, True)
    if crime_state is None:
        result["verdict"] = "NO_CRIME"
        out_path.write_text(json.dumps(result, indent=1,
                                       default=str))
        log("NO_CRIME — see attempts")
        return 1

    after = collect_justice(client, full=True)
    # Let witnesses finish reporting if the first collect caught
    # the crime before its witness reports landed: run briefly
    # and re-collect once (recorded, not hidden).
    crimes = (after.get("justice") or {}).get("crimes") or []
    if crimes and not any(c.get("witnesses") for c in crimes):
        log("crime has no witnesses yet; running 30s and "
            "re-collecting")
        actions.set_paused(client, False)
        time.sleep(30)
        actions.set_paused(client, True)
        after = collect_justice(client, full=True)
        result["witness_wait"] = True

    tick_after = (after.get("status") or {}).get("year_tick")
    events = justice.justice_event(prev, after, tick=tick_after)
    refire = justice.justice_event(after, after, tick=tick_after)
    section = justice.parse_justice_probe(after.get("justice") or {})
    citizens = (after.get("units") or {}).get("citizens") or []
    summaries = [justice.summarize_case(
        c, section["incidents"], citizens)
        for c in section["crimes"]]
    lines = justice.justice_snapshot_lines(after)
    att = attention.build_attention(after, None)
    justice_att = [a for a in att if "justice" in str(a.get("kind"))
                   or a.get("kind") in ("crime",
                                        "punishment_downgrade",
                                        "no_sheriff", "jail_short",
                                        "mandate_expiring")]
    result.update({
        "verdict": "CRIME",
        "after_status": after.get("status"),
        "after_justice": after.get("justice"),
        "events_baseline_to_after": events,
        "events_after_to_after_refire": refire,
        "detect_new_crimes": justice.detect_new_crimes(
            [], section["crimes"]),
        "summaries": summaries,
        "snapshot_lines": lines,
        "attention_justice": justice_att,
        "citizens_after": [{
            k: c.get(k) for k in ("id", "name", "mood",
                                  "mood_name", "pos")}
            for c in citizens],
    })
    out_path.write_text(json.dumps(result, indent=1, default=str))
    log(f"events: {json.dumps(events, default=str)}")
    log(f"refire: {refire}")
    log(f"summaries: {json.dumps(summaries, default=str)}")
    log(f"snapshot lines: {lines}")
    log(f"attention justice: {json.dumps(justice_att, default=str)}")
    print("CRIME-LEG-OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

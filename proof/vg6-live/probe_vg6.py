#!/usr/bin/env python3
"""VG-6 live re-proof probe (scratch only, RPC 5001).

Reads the paused scratch fort through the exact daemon sell-list
path pieces: observe.run_item_values_dump (probe_item_values.lua)
-> valuation.to_sell_list_goods -> trading.build_sell_list, with
the daemon's can_trade filter applied for the headline list and
without it for the guard-reason list. The same live records are
also run through the pre-fix modules (efe4940^, extracted via
`git show`) as the before/negative control.

Usage: .venv/bin/python proof/vg6-live/probe_vg6.py LABEL OUT.json
"""
import collections
import importlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import observe, trading, valuation  # noqa: E402
from dfagent_harness.trade_screen import ELF_BANNED_TOKENS  # noqa: E402

OLD_REF = "efe4940^"


def load_old():
    tmp = Path(tempfile.mkdtemp(prefix="vg6-old-"))
    pkg = tmp / "oldpkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    for mod in ("trade_screen", "trading", "valuation"):
        src = subprocess.run(
            ["git", "-C", str(ROOT), "show",
             f"{OLD_REF}:src/dfagent_harness/{mod}.py"],
            capture_output=True, text=True, check=True).stdout
        (pkg / f"{mod}.py").write_text(src)
    sys.path.insert(0, str(tmp))
    return (importlib.import_module("oldpkg.trading"),
            importlib.import_module("oldpkg.valuation"))


def targets(goods):
    out = []
    for g in goods:
        name = g["name"].lower()
        if (g["category"] == "refuse" or g.get("type") in
                ("ANVIL", "CORPSE", "REMAINS", "CORPSEPIECE")
                or name.endswith((" pick", " axe", " anvil"))
                or g["category"] in ("drink", "food")):
            out.append({k: g.get(k) for k in
                        ("name", "type", "category", "material",
                         "material_token", "value", "weight",
                         "count", "can_trade", "artifact",
                         "mandated")})
    return out


def verdict(sell_list, goods):
    sell_names = [s["name"] for s in sell_list["sell"]]
    never = {n["name"]: n["reasons"]
             for n in sell_list["never_sell"]}
    rows = []
    for g in targets(goods):
        rows.append({
            "name": g["name"], "type": g.get("type"),
            "category": g["category"], "count": g["count"],
            "value": g["value"], "can_trade": g["can_trade"],
            "offered": g["name"] in sell_names,
            "reasons": never.get(g["name"], []),
        })
    return rows


def main():
    label, out_path = sys.argv[1], sys.argv[2]
    client = DFHackClient("127.0.0.1", 5001, timeout=300.0)
    paused = client.run_lua(
        "print(tostring(df.global.pause_state))").strip()
    tick = client.run_lua(
        "print(df.global.cur_year_tick)").strip()
    state = observe.collect(
        client, sections=("status", "stocks", "buildings",
                          "caravans"), timeout=120.0)
    t0 = time.monotonic()
    dump = observe.run_item_values_dump(client, timeout=300.0)
    probe_s = round(time.monotonic() - t0, 1)
    assert dump.get("ok"), dump
    records = dump["records"]
    goods = valuation.to_sell_list_goods(
        records, banned_tokens=ELF_BANNED_TOKENS)
    daemon_goods = [g for g in goods
                    if g.get("can_trade") is not False]
    sell_daemon = trading.build_sell_list(state, daemon_goods)
    sell_all = trading.build_sell_list(state, goods)

    old_trading, old_valuation = load_old()
    old_goods = old_valuation.to_sell_list_goods(
        records, banned_tokens=ELF_BANNED_TOKENS)
    old_daemon_goods = [g for g in old_goods
                        if g.get("can_trade") is not False]
    old_sell = old_trading.build_sell_list(state, old_daemon_goods)
    old_sell_all = old_trading.build_sell_list(state, old_goods)

    status = state.get("status") or {}
    buildings = state.get("buildings") or {}
    blist = buildings.get("list") if isinstance(buildings, dict) \
        else buildings
    depot = any(isinstance(b, dict)
                and b.get("type") == "TradeDepot"
                for b in (blist or []))
    norm = [valuation.normalise_item_record(r) for r in records]
    summary = {
        "label": label,
        "paused_lua": paused, "cur_year_tick": tick,
        "status": status,
        "stocks_head": {k: (state.get("stocks") or {}).get(k)
                        for k in ("drink", "food", "wood")},
        "collect_errors": state.get("errors"),
        "depot": depot,
        "caravans": state.get("caravans"),
        "probe_s": probe_s,
        "records": len(records),
        "record_types": dict(collections.Counter(
            r["type"] for r in records).most_common()),
        "material_value_nonnull": sum(
            1 for r in records if r.get("material_value") is not None),
        "value_match": dict(collections.Counter(
            str(r.get("value_match")) for r in norm)),
        "weight_zero_records": sum(
            1 for r in records if r.get("weight") == 0),
        "goods": len(goods),
        "category_totals": dict(collections.Counter(
            {c: sum(g["count"] for g in goods
                    if g["category"] == c)
             for c in {g["category"] for g in goods}})),
        "targets_current_daemon": verdict(sell_daemon, goods),
        "targets_current_all": verdict(sell_all, goods),
        "targets_old_daemon": verdict(old_sell, old_goods),
        "targets_old_all": verdict(old_sell_all, old_goods),
        "sell_daemon": sell_daemon,
        "sell_all_summary": sell_all["summary"],
        "old_sell_daemon_summary": old_sell["summary"],
        "old_sell_all_summary": old_sell_all["summary"],
        "old_offered_names": [s["name"] for s in old_sell["sell"]],
        "old_offered_all_names": [s["name"]
                                  for s in old_sell_all["sell"]],
    }
    Path(out_path).write_text(json.dumps(summary, indent=1,
                                         default=str))
    raw = Path(out_path).with_suffix(".records.json")
    raw.write_text(json.dumps(records, default=str))
    print(json.dumps({
        k: summary[k] for k in
        ("label", "paused_lua", "cur_year_tick", "depot",
         "probe_s", "records", "material_value_nonnull",
         "value_match", "weight_zero_records", "goods",
         "category_totals")}, indent=1, default=str))
    print("status:", json.dumps(status, default=str)[:600])
    print("stocks_head:", summary["stocks_head"],
          "errors:", state.get("errors"))
    print("current daemon:", sell_daemon["summary"])
    print("old daemon:", old_sell["summary"])
    for row in summary["targets_current_all"]:
        print("CUR", row)
    for row in summary["targets_old_all"]:
        if row["offered"]:
            print("OLD-OFFERED", row)


if __name__ == "__main__":
    main()

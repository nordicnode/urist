"""Offline probe: workshop-present + stone-0 legs of the slab chain.

Legs probed (all offline, Athelunol fixture, stone 0):
  A. decide() rule 4a, mason present — merged fix control.
  B. assembler.suggest() dying-insane path, mason present.
  C. planner 1d2 last-dwarf-insane branch, mason present
     (gates passing, and gates failing).
  D. next_slab_step / decide() with a ConstructSlab job already
     in flight + stone 0, mason present.
"""
import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, "src")
sys.path.insert(0, "tests")

from test_planner import _add_building, _sites  # noqa: E402
from dfagent_harness.planner import decide  # noqa: E402
from dfagent_harness.slab import next_slab_step  # noqa: E402
from dfagent_harness.assembler import suggest  # noqa: E402
from dfagent_harness.stone_dig import next_dig_plan  # noqa: E402

FIXTURE = Path("tests/fixtures/observe-athelunol.json")


def load_state():
    return json.loads(FIXTURE.read_text())


def site():
    return {"stairs": (97, 97, 175),
            "room": (94, 94, 174, 100, 100, 174),
            "surface_z": 175}


def slab_rows(decisions):
    return [d for d in decisions if (d.goal_key or "").startswith("slab:")]


def show(label, decisions):
    print(f"--- {label}")
    for d in decisions:
        print(f"  {d.goal_key} | {d.action} | {d.decision[:110]}")
    if not decisions:
        print("  (no decisions)")


# Leg A: decide() control — mason present, stone 0, site on hand.
st = load_state()
_add_building(st, "Workshop", subtype="Masons")
dec = decide(st, dig_site=site(), sites=_sites(), ghost_name="Litast")
show("A decide() mason-present stone-0", slab_rows(dec))

# Leg B: suggest() dying-insane + drink in stock.
# suggest() needs an attention item kind=dying_dwarf whose text
# is NOT a low-drink item, and _dying_drink_low(state) False
# (drink in stock). Ghost must be named in state units.ghosts.
st = load_state()
_add_building(st, "Workshop", subtype="Masons")
st["stocks"]["drink_units"] = 85
st["units"]["ghosts"] = [{"id": 1, "name": "Litast",
                          "race": "DWARF", "pos": [90, 90, 175]}]
items = [{"kind": "dying_dwarf",
          "text": "Urist McDwarf is dying of thirst and will not drink"}]
print("--- B suggest() mason-present stone-0, dying insane, drink in stock")
print("  ->", suggest(st, items, sites=_sites(), live=True, dig_site=site()))
print("  -> (live=False)", suggest(st, items, sites=_sites(), live=False, dig_site=site()))

# Leg C: 1d2 — one living citizen, insane, mason present, stone 0.
st = load_state()
_add_building(st, "Workshop", subtype="Masons")
citizens = st["units"]["citizens"]
keep = citizens[0]
keep["mood_name"] = "Melancholy"
# _is_mood_insane reads mood flags; inspect what it needs.
from dfagent_harness.planner import _is_mood_insane  # noqa: E402
print("--- C0 _is_mood_insane on tweaked citizen:", _is_mood_insane(keep),
      "| keys:", sorted(keep.keys()))
st["units"]["citizens"] = [keep]
dec = decide(st, dig_site=site(), sites=_sites(), ghost_name="Litast")
rows = [d for d in dec if "last-dwarf" in (d.goal_key or "")
        or (d.goal_key or "").startswith("slab:")]
show("C 1d2 mason-present stone-0 gates-passing", rows)
for d in rows:
    if "last-dwarf" in (d.goal_key or ""):
        print("  FULL 1d2 reason:", d.reason)

# Leg C2: gates failing (no able miner).
st = load_state()
_add_building(st, "Workshop", subtype="Masons")
for c in st["units"]["citizens"]:
    if "MINE" in (c.get("labors") or []):
        c["stress"] = {"level": 0, "category": 0}
st["units"]["citizens"] = [st["units"]["citizens"][0]]
st["units"]["citizens"][0]["mood_name"] = "Melancholy"
dec = decide(st, dig_site=site(), sites=_sites(), ghost_name="Litast")
rows = [d for d in dec if "last-dwarf" in (d.goal_key or "")
        or (d.goal_key or "").startswith(("slab:", "expansion:"))]
show("C2 1d2 mason-present stone-0 gates-failing", rows)
for d in rows:
    print("  FULL:", d.goal_key, "|", d.reason)

# Leg D: in-flight ConstructSlab job + stone 0, mason present.
st = load_state()
_add_building(st, "Workshop", subtype="Masons")
st["jobs"]["list"].append(
    {"type": "ConstructSlab", "building_id": 99, "status": "active"})
from dfagent_harness.planner import state_summary  # noqa: E402
summary = state_summary(st)
plan = next_dig_plan(site())
step = next_slab_step(summary, "Litast", st["jobs"]["list"],
                      summary.get("items_by_type"), [],
                      dig_plan=plan, dig_ready=True)
print("--- D next_slab_step in-flight ConstructSlab + stone 0:", step)
dec = decide(st, dig_site=site(), sites=_sites(), ghost_name="Litast")
show("D decide() in-flight ConstructSlab + stone 0",
     [d for d in dec if (d.goal_key or "").startswith(("slab:", "expansion:"))])

# Leg B2: same as B but with a farm plot on hand — what does the
# suggestion fall through to once the farm fallback cannot fire?
st = load_state()
_add_building(st, "Workshop", subtype="Masons")
st["stocks"]["drink_units"] = 30  # >20 (breaking case) but <50 (proactive brew)
st["units"]["ghosts"] = [{"id": 1, "name": "Litast",
                          "race": "DWARF", "pos": [90, 90, 175]}]
st["buildings"]["list"].append({"id": 7, "type": "FarmPlot"})
_add_building(st, "Workshop", subtype="Still")
items = [{"kind": "dying_dwarf",
          "text": "Urist McDwarf is dying of thirst and will not drink"}]
print("--- B2 suggest() mason-present stone-0, farm exists")
print("  ->", suggest(st, items, sites=_sites(), live=True, dig_site=site()))

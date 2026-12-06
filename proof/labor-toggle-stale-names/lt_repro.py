"""Reproduce the affordance Arm A labor_toggle failures (sa_armA_run.jsonl).

Exact A/B calls: tick 4 Kib Rakustzim/FARMING, tick 4 Aban Godensat/FARMING,
tick 5 Obok Sholididen/FARMER (all ok=0, reason 'unknown labor: ...').
Controls: same names with PLANT (the real df.unit_labor name), and a
genuinely unknown name with PLANT (what a stale-name failure looks like).
"""
import sys
sys.path.insert(0, '/home/mikey/urist-worktrees/labor-toggle-stale-names/src')
from dfhack_rpc import DFHackClient
from dfagent_harness.actions import labor_toggle, _Fail
from dfagent_harness.observe import collect

client = DFHackClient("127.0.0.1", 5003, timeout=30.0)

def attempt(unit, labor, on=True):
    try:
        r = labor_toggle(client, unit, labor, on)
        print(f"  {unit!r} {labor} -> ok={r.ok} reason={r.reason!r}")
        return r
    except _Fail as e:
        print(f"  {unit!r} {labor} -> _Fail kind={e.kind} msg={e.args[0]!r}")
        return None
    except Exception as e:
        print(f"  {unit!r} {labor} -> {type(e).__name__}: {e}")
        return None

print("== A/B exact replays (names as the model had them from the snapshot) ==")
attempt("Kib Rakustzim", "FARMING")
attempt("Aban Godensat", "FARMING")
attempt("Obok Sholididen", "FARMER")
print("== armA_fixed replay ==")
attempt("Tirist Rigòthnóton", "FARMING")
print("== control: same names, real labor token PLANT ==")
attempt("Tirist Rigòthnóton", "PLANT")
attempt("Kib Rakustzim", "PLANT")
print("== control: genuinely unknown name (what stale-name failure looks like) ==")
attempt("Nobody Here", "PLANT")
print("== verify PLANT landed on re-read ==")
state = collect(client)
for c in (state.get("units") or {}).get("citizens") or []:
    if c.get("name") in ("Tirist Rigòthnóton", "Kib Rakustzim"):
        print(f"  {c.get('name')!r} labors now include PLANT: {'PLANT' in (c.get('labors') or [])} (labors={c.get('labors')})")
print("== cleanup: turn PLANT back off on both ==")
attempt("Tirist Rigòthnóton", "PLANT", on=False)
attempt("Kib Rakustzim", "PLANT", on=False)
state = collect(client)
for c in (state.get("units") or {}).get("citizens") or []:
    if c.get("name") in ("Tirist Rigòthnóton", "Kib Rakustzim"):
        print(f"  {c.get('name')!r} PLANT after cleanup: {'PLANT' in (c.get('labors') or [])}")

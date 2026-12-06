"""Redo of the verify.py craftsdwarf CONTROL phase only.

Run 3's control was weak: the craftsdwarf build never placed
("site not free: tile 111,90 is SHRUB"), so only 2 polls ran
and no craftsdwarf construction was ever pending — BASE==FIXED
held, but trivially (both silent with nothing pending). This
redo clears the shrubs in the 3x3 footprint first, then places
the craftsdwarf workshop and polls BASE vs FIXED on the same
live states while it is pending. Craftsdwarf is unmapped, so
the two rules must AGREE on every poll (same suspends, or
both silent) — the fix changes nothing for unmapped kinds.

Reuses verify.py's machinery (same BASE from git show, same
FIXED from this branch, same evaluate/setup/wait helpers) by
importing it as a module. Own log: control.jsonl. The game
must be freshly reloaded pristine and paused before launch
(start_scratch.py); the daemon is not needed here — all work
is direct RPC, so no health check and no daemon stop.
"""
import importlib.util
import json
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parents[1]
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "r1e2_verify", str(HERE / "verify.py"))
verify = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verify)

OUT = HERE / "control.jsonl"
BEMBUL = verify.BEMBUL
CRAFT_SITE = verify.CRAFT_SITE
FOOTPRINT = (109, 88, 65, 111, 90, 65)


def log(obj: dict) -> None:
    obj = {"t_wall": time.time(), **obj}
    with OUT.open("a") as f:
        f.write(json.dumps(obj, default=str) + "\n")


def footprint_clear(client: DFHackClient) -> bool:
    """True when no GatherPlants job remains in the footprint."""
    s = verify.collect(client)
    jobs = s["jobs"]
    for j in jobs:
        if not isinstance(j, dict):
            continue
        if j.get("type") != "GatherPlants":
            continue
        p = j.get("pos") or []
        if len(p) == 3 and FOOTPRINT[0] <= p[0] <= FOOTPRINT[3] \
                and FOOTPRINT[1] <= p[1] <= FOOTPRINT[4] \
                and p[2] == FOOTPRINT[2]:
            return False
    return True


def main() -> int:
    if OUT.exists():
        OUT.unlink()
    verify.OUT = OUT
    client = DFHackClient(port=verify.RPC_PORT, timeout=30.0)
    client.run_lua("dfh_print('hi')")
    paused = False
    for _ in range(5):
        try:
            paused = actions.get_paused(client)
            break
        except Exception as exc:  # noqa: BLE001 - retry
            log({"phase": "health", "step": "get_paused_retry",
                 "error": str(exc)[:200]})
            time.sleep(5)
    assert paused, "game not paused at start"
    full = observe.collect(client, timeout=120.0)
    fs = state_summary(full)
    clothes = [c for c in fs["citizen_list"]
               if "CLOTHESMAKER" in (c.get("labors") or [])]
    log({"phase": "census", "citizens": len(fs["citizen_list"]),
         "clothesmaker": [(c.get("name"), c.get("id"))
                          for c in clothes]})
    assert [c.get("id") for c in clothes] == [BEMBUL], \
        "sole CLOTHESMAKER holder is not Bembul 13525"

    summary: dict = {"polls": 0, "agree": 0, "disagree": [],
                     "build_ok": None, "build_error": None}
    try:
        used_boxes: list = []
        verify.setup_work(client, "craftsdwarf", used_boxes)
        verify.wait_bembul_busy(client, "craftsdwarf", used_boxes)

        # Clear the footprint shrubs (run 3 died on tile 111,90).
        # "no shrubs in area" means the queue work already
        # cleared them (the footprint sits inside rotation box 2)
        # — that is success, not failure.
        try:
            g = actions.designate_gather(client, FOOTPRINT)
            log({"phase": "craftsdwarf", "step": "clear_footprint",
                 "ok": g.ok, "reason": (g.reason or "")[:200]})
            t0 = time.monotonic()
            while not footprint_clear(client):
                if time.monotonic() - t0 > 300:
                    raise RuntimeError(
                        "footprint shrubs never cleared")
                verify.ensure_running(client, "craftsdwarf")
                time.sleep(10)
        except Exception as exc:  # noqa: BLE001 - already clear
            if "no shrubs in area" not in str(exc):
                raise
            log({"phase": "craftsdwarf",
                 "step": "footprint_already_clear"})
        log({"phase": "craftsdwarf", "step": "footprint_clear"})

        # Place + poll. Poll IMMEDIATELY (no placement-check
        # sleep): the craftsdwarf build completes in <~20s wall,
        # so a 20s sleep before the first poll misses the whole
        # pending window (attempt 2 got 1 poll, pend already []).
        # A placement error surfaces in the loop via slot["error"].
        slot = verify.run_build(client, "craftsdwarf", CRAFT_SITE)
        t0 = time.monotonic()
        retries = 0
        while time.monotonic() - t0 < 600:
            if "error" in slot:
                err = slot["error"]
                log({"phase": "craftsdwarf", "step": "build_error",
                     "attempt": retries, "error": err[:300]})
                if "SHRUB" not in err or retries >= 2:
                    summary["build_error"] = err[:300]
                    break
                retries += 1
                try:
                    actions.designate_gather(client, FOOTPRINT)
                except Exception:  # noqa: BLE001 - already clear
                    pass
                t1 = time.monotonic()
                while not footprint_clear(client):
                    if time.monotonic() - t1 > 180:
                        break
                    time.sleep(10)
                slot = verify.run_build(client, "craftsdwarf",
                                        CRAFT_SITE)
                t0 = time.monotonic()
                continue
            verify.ensure_running(client, "craftsdwarf")
            ev = verify.evaluate(client, {})
            ev["phase"] = "craftsdwarf"
            ev["step"] = "poll"
            log(ev)
            summary["polls"] += 1
            if ev["base"] == ev["fixed"]:
                summary["agree"] += 1
            else:
                summary["disagree"].append(
                    {"tick": ev["tick"], "base": ev["base"],
                     "fixed": ev["fixed"]})
            if ev["gp_unassigned"] < 40:
                verify.designate_next_box(client, "craftsdwarf",
                                          used_boxes)
            if not slot["thread"].is_alive():
                break
            time.sleep(5)
        res = slot.get("result") if slot else None
        summary["build_ok"] = bool(
            res is not None and getattr(res, "ok", False))
        if res is not None:
            summary["build_reason"] = (getattr(res, "reason", "")
                                       or "")[:300]
        log({"phase": "craftsdwarf", "step": "build_done",
             "ok": summary["build_ok"],
             "reason": summary.get("build_reason", "")})
    finally:
        r = actions.labor_toggle(client, BEMBUL, "HERBALIST", False)
        log({"phase": "restore", "step": "labor_toggle_off",
             "ok": r.ok})
        actions.set_paused(client, True)
        log({"phase": "restore", "step": "paused",
             "paused": actions.get_paused(client)})

    (HERE / "control-summary.json").write_text(
        json.dumps(summary, indent=1, default=str))
    print("SUMMARY " + json.dumps(summary, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

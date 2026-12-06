#!/usr/bin/env python3
"""Measure build_workshop claim / walk / build times live on scratch.

One run per tag: fresh pristine 337-04-08 reload, census the
own-labor holder, gather-pin the holder near a target zone
(HERBALIST + a gather box, holder-first suspends executed from
the live `construction_boundary_actions` each poll — the live
loop's own mechanism, rule 1e2 as merged), place the workshop
via the real `build_workshop` in a thread (default budgets),
and poll until it finishes or 40,000 ticks pass. Per poll the
script records the game tick, the holder's position and job,
the construction job's worker, and the stage, so the run splits
into claim (placement -> holder takes the job), walk (claim ->
holder arrives at the site) and build (arrival -> stage done).

Runs:
  G-VG34    guard check only (clothier, second call while pending)
  C-NEAR    clothier, holder pinned near the site
  C-FAR-NW  clothier, holder pinned at the NW map corner
  C-MID     clothier, holder pinned mid-map
  C-FAR-NE  clothier, holder pinned at the NE map corner
  F-NEAR    forge, holder pinned near the site (if the fort
            supports a forge: a forge-labor holder + an anvil)
  F-FAR-NW  forge, holder pinned at the NW map corner

Scratch only (display :107 / RPC 5007, own DF tree); never the
live daemon or live fort S2. Every poll is appended to
<tag>.jsonl as it happens and each run writes <tag>-summary.json
when it ends, so a failure mid-list keeps the finished runs.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \\
    proof/build-workshop-tick-budget/measure.py \\
    G-VG34 C-NEAR C-FAR-NW C-MID C-FAR-NE F-NEAR F-FAR-NW
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402
from dfagent_harness.survival import (  # noqa: E402
    EAT_SUSPENDABLE_JOBS, construction_boundary_actions)

RPC_PORT = 5007
BEMBUL = 13525
CLOTHIER_SITE = (100, 96, 65)
FORGE_SITE = (110, 82, 65)
FORGE_ALT_SITE = (109, 88, 65)
CLOTHIER_ALT_SITE = (109, 88, 65)
FORGE_LABORS = ("FORGE_WEAPON", "FORGE_ARMOR", "FORGE_FURNITURE",
                "METAL_CRAFT")
GENERIC_BOXES = [(40, 40, 65, 100, 100, 65),
                 (100, 40, 65, 160, 100, 65),
                 (40, 100, 65, 100, 160, 65),
                 (100, 100, 65, 160, 160, 65),
                 (85, 85, 65, 115, 115, 65)]
import os as _os

TICK_CAP = int(_os.environ.get("BWTB_TICK_CAP", "40000"))
WALL_CAP_S = 3600.0
# Poll sleep (seconds) between polls. Default 3 s (dense polling,
# ~400-550 ticks per poll). The slow-poll control run sets
# BWTB_POLL_SLEEP_S=90 to test whether the dense polling itself
# (game held paused for collects most of the wall time) inflates
# the tick totals: phases go coarse, but tick_place/tick_done
# stay exact, so the TOTAL stays comparable.
POLL_SLEEP_S = float(_os.environ.get("BWTB_POLL_SLEEP_S", "3"))

RUNS = {
    "G-VG34": {"kind": "clothier", "site": CLOTHIER_SITE,
               "pin": (85, 85, 65, 115, 115, 65), "guard_only": True},
    "C-NEAR": {"kind": "clothier", "site": CLOTHIER_SITE,
               "pin": (85, 85, 65, 115, 115, 65)},
    # Slow-poll control: same setup as C-NEAR, but the poll loop
    # sleeps 90 s between polls (BWTB_POLL_SLEEP_S=90) so the
    # game runs mostly free. Phases go coarse; the TOTAL stays
    # exact and is the discriminator for whether dense polling
    # itself inflates the tick totals.
    "C-SLOWPOLL": {"kind": "clothier", "site": CLOTHIER_SITE,
                   "pin": (85, 85, 65, 115, 115, 65)},
    "C-FAR-NW": {"kind": "clothier", "site": CLOTHIER_SITE,
                 "pin": (5, 5, 65, 35, 35, 65)},
    "C-MID": {"kind": "clothier", "site": CLOTHIER_SITE,
              "pin": (45, 45, 65, 75, 75, 65)},
    "C-FAR-NE": {"kind": "clothier", "site": CLOTHIER_SITE,
                 "pin": (125, 5, 65, 155, 35, 65)},
    # Repeat of C-FAR-NE with a 60,000-tick cap
    # (BWTB_TICK_CAP=60000): the first C-FAR-NE run hit the
    # 40,000 cap still at stage 0, so its total is censored.
    # The repeat pins the tail's actual finish instead of
    # leaving the worst observation open-ended.
    "C-FAR-NE2": {"kind": "clothier", "site": CLOTHIER_SITE,
                  "pin": (125, 5, 65, 155, 35, 65)},
    "F-NEAR": {"kind": "forge", "site": FORGE_SITE,
               "pin": (85, 85, 65, 115, 115, 65)},
    "F-FAR-NW": {"kind": "forge", "site": FORGE_SITE,
                 "pin": (5, 5, 65, 35, 35, 65)},
}


def cheb(a, b) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def manh(a, b) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


class Run:
    def __init__(self, tag: str, cfg: dict):
        self.tag = tag
        self.cfg = cfg
        self.out = HERE / f"{tag}.jsonl"
        self.summary_path = HERE / f"{tag}-summary.json"
        self.client = DFHackClient(port=RPC_PORT, timeout=30.0)
        self.used_boxes: list = []
        self.holder_id: int | None = None
        self.holder_name: str | None = None
        self.enabled_labors: list[str] = []

    def log(self, obj: dict) -> None:
        obj["tag"] = self.tag
        obj["t_wall"] = round(time.time(), 1)
        with open(self.out, "a") as f:
            f.write(json.dumps(obj, default=str) + "\n")
        print(json.dumps(obj, default=str)[:600], flush=True)

    def collect(self) -> dict:
        try:
            state = observe.collect(
                self.client,
                sections=("status", "units", "jobs", "buildings"),
                timeout=120.0)
        except Exception:
            time.sleep(5)
            self.client = DFHackClient(port=RPC_PORT, timeout=30.0)
            state = observe.collect(
                self.client,
                sections=("status", "units", "jobs", "buildings"),
                timeout=120.0)
        return state_summary(state)

    def ensure_running(self) -> None:
        try:
            if actions.get_paused(self.client):
                actions.set_paused(self.client, False)
                self.log({"step": "re_unpaused",
                          "note": "game was paused mid-run; "
                                  "unpaused again"})
        except Exception as exc:  # noqa: BLE001 - next poll retries
            self.log({"step": "re_unpause_failed",
                      "error": str(exc)[:200]})

    def designate_next_box(self, boxes: list) -> bool:
        for box in boxes:
            if list(box) in self.used_boxes:
                continue
            try:
                g = actions.designate_gather(self.client, box)
                self.used_boxes.append(list(box))
                self.log({"step": "designate_gather",
                          "box": list(box), "ok": g.ok,
                          "reason": (g.reason or "")[:200]})
                return True
            except Exception as exc:  # noqa: BLE001 - try next
                self.log({"step": "designate_gather",
                          "box": list(box),
                          "failed": str(exc)[:200]})
        return False

    def census(self) -> dict:
        s = self.collect()
        cits = s["citizen_list"]
        kind = self.cfg["kind"]
        if kind == "clothier":
            holders = [c for c in cits
                       if "CLOTHESMAKER" in (c.get("labors") or [])]
        else:
            holders = [c for c in cits
                       if set(c.get("labors") or []) & set(FORGE_LABORS)]
        sane = [c for c in holders if (c.get("mood") or -1) == -1]
        pick = sane[0] if sane else (holders[0] if holders else None)
        info = {"citizens": len(cits), "tick": s.get("tick"),
                "holders": [(c.get("name"), c.get("id"),
                             c.get("mood"), c.get("pos"))
                            for c in holders]}
        self.log({"step": "census", **info})
        if pick is None and kind == "forge":
            # No forge holder on the pristine fort: enable
            # FORGE_WEAPON on Bembul (the forge-anvil track's
            # grounding route) so the forge can be claimed at all.
            r = actions.labor_toggle(self.client, BEMBUL,
                                     "FORGE_WEAPON", True)
            self.enabled_labors.append("FORGE_WEAPON")
            self.log({"step": "labor_toggle_forge_holder",
                      "ok": r.ok, "reason": (r.reason or "")[:200]})
            assert r.ok, "FORGE_WEAPON toggle failed"
            pick = {"id": BEMBUL, "name": "Bembul Ustuthvúsh"}
            info["forge_holder_enabled"] = BEMBUL
        assert pick is not None, f"no holder for {kind}"
        self.holder_id = pick["id"]
        self.holder_name = pick.get("name")
        info["holder_id"] = self.holder_id
        info["holder_name"] = self.holder_name
        return info

    def setup_pin(self) -> dict:
        """HERBALIST on the holder + pin gather box, then unpause.

        Returns the holder's state when setup finished (busy on a
        suspendable job, or idle after the 600 s cap — an idle
        holder is still a valid measurement, the timeout track's
        case, and is tagged as such).
        """
        holder = self.holder_id
        assert holder is not None
        s = self.collect()
        me = next((c for c in s["citizen_list"]
                   if c.get("id") == holder), None)
        labors = (me or {}).get("labors") or []
        if "HERBALIST" not in labors:
            r = actions.labor_toggle(self.client, holder,
                                     "HERBALIST", True)
            self.enabled_labors.append("HERBALIST")
            self.log({"step": "labor_toggle_herbalist",
                      "ok": r.ok, "reason": (r.reason or "")[:200]})
            assert r.ok, "HERBALIST toggle failed"
        boxes = [self.cfg["pin"]] + [b for b in GENERIC_BOXES
                                     if list(b) != list(self.cfg["pin"])]
        assert self.designate_next_box(boxes), \
            "no gather box had shrubs"
        actions.set_paused(self.client, False)
        t0 = time.monotonic()
        last = {}
        while time.monotonic() - t0 < 600:
            self.ensure_running()
            ev = self.poll_state()
            last = ev
            if ev["holder_job"] in EAT_SUSPENDABLE_JOBS:
                self.log({"step": "holder_busy", **ev})
                return {"holder_state_at_place": "busy",
                        "holder_job": ev["holder_job"]}
            if ev["gp_unassigned"] < 40:
                self.designate_next_box(boxes)
            time.sleep(5)
        self.log({"step": "holder_never_busy",
                  "note": "600 s cap; placing with holder idle — "
                          "the timeout track's case",
                  **last})
        return {"holder_state_at_place": "idle",
                "holder_job": last.get("holder_job")}

    def ev_from_state(self, s: dict) -> dict:
        """One light poll from an already-collected state: tick,
        holder pos/job, pending job, stage."""
        cits = s["citizen_list"]
        jobs = s["jobs"]
        buildings = s["buildings"]
        me = next((c for c in cits if c.get("id") == self.holder_id),
                  None)
        job = (me or {}).get("job") if me else None
        site = self.cfg["site"]
        center = [site[0] + 1, site[1] + 1, site[2]]
        subtype = {"clothier": "Clothiers",
                   "forge": "MetalsmithsForge"}[self.cfg["kind"]]
        bldg = next((b for b in buildings
                     if isinstance(b, dict)
                     and b.get("subtype") == subtype
                     and b.get("center") == center), None)
        cjob = None
        if bldg is not None:
            cjob = next((j for j in jobs
                         if isinstance(j, dict)
                         and j.get("type") == "ConstructBuilding"
                         and j.get("pos") == center), None)
        pos = (me or {}).get("pos")
        return {
            "tick": s.get("tick"),
            "paused": s.get("paused"),
            "holder_pos": pos,
            "holder_job": (job.get("type")
                           if isinstance(job, dict) else None),
            "holder_job_id": (job.get("id")
                              if isinstance(job, dict) else None),
            "holder_idle": (me or {}).get("idle"),
            "building_id": bldg.get("id") if bldg else None,
            "stage": bldg.get("construction_stage") if bldg else None,
            "cjob_id": cjob.get("id") if cjob else None,
            "cjob_worker": cjob.get("worker") if cjob else None,
            "cjob_suspend": cjob.get("suspend") if cjob else None,
            "dist_cheb": cheb(pos, center) if pos else None,
            "dist_manh": manh(pos, center) if pos else None,
            "gp_unassigned": sum(
                1 for j in jobs
                if isinstance(j, dict)
                and j.get("type") == "GatherPlants"
                and not j.get("worker")),
            "n_idle": sum(1 for c in cits if c.get("job") is None),
        }

    def poll_state(self) -> dict:
        return self.ev_from_state(self.collect())

    def evaluate_cba(self, state: dict,
                     suspended_map: dict) -> list:
        """Run the live holder-first rule on the poll's own state
        and return its decisions (logged by the caller)."""
        return construction_boundary_actions(
            state["citizen_list"], state["jobs"],
            state["buildings"],
            construction_suspended=suspended_map)

    def run_build_thread(self, kind: str, site) -> dict:
        slot: dict = {}

        def _go() -> None:
            try:
                c = DFHackClient(port=RPC_PORT, timeout=30.0)
                slot["result"] = actions.build_workshop(c, kind, site)
            except Exception as exc:  # noqa: BLE001 - recorded
                slot["error"] = str(exc)

        th = threading.Thread(target=_go, daemon=True)
        th.start()
        slot["thread"] = th
        return slot

    def site_free(self, site) -> bool:
        """Probe one candidate site while paused (same probe
        build_workshop runs first)."""
        try:
            out = actions._run_helper(
                self.client, "probe_site.lua",
                {"x": site[0], "y": site[1], "z": site[2],
                 "width": 3, "height": 3,
                 "from_x": None, "from_y": None, "from_z": None},
                timeout=30.0)
            return bool(out.get("ok") and out.get("free"))
        except Exception as exc:  # noqa: BLE001 - treat as not free
            self.log({"step": "site_probe_failed", "site": list(site),
                      "error": str(exc)[:200]})
            return False

    def guard_check(self) -> dict:
        """VG-34: while a clothier is pending, a second
        build_workshop for the kind must wait on the pending one
        instead of placing a second workshop. Small tick budget
        so the check itself returns in ~200 ticks."""
        s = self.collect()
        before = len(s["buildings"])
        t0 = time.monotonic()
        try:
            r = actions.build_workshop(
                self.client, "clothier", CLOTHIER_ALT_SITE,
                build_timeout=600.0, build_tick_budget=200.0)
            outcome = {"ok": r.ok, "error_kind": r.error_kind,
                       "reason": r.reason,
                       "detail": r.detail}
        except Exception as exc:  # noqa: BLE001 - recorded
            outcome = {"raised": str(exc)}
        s2 = self.collect()
        after = len(s2["buildings"])
        clothiers = [b for b in s2["buildings"]
                     if isinstance(b, dict)
                     and b.get("subtype") == "Clothiers"]
        result = {"step": "vg34_guard_check",
                  "wall_s": round(time.monotonic() - t0, 1),
                  "buildings_before": before,
                  "buildings_after": after,
                  "clothier_buildings": len(clothiers),
                  **outcome}
        self.log(result)
        return result

    def run(self) -> dict:
        if self.out.exists():
            self.out.unlink()
        summary: dict = {"tag": self.tag, "kind": self.cfg["kind"],
                         "site": list(self.cfg["site"]),
                         "pin_box": list(self.cfg["pin"]),
                         "poll_sleep_s": POLL_SLEEP_S}
        try:
            r = subprocess.run(
                ["/home/mikey/urist/.venv/bin/python",
                 str(HERE / "start_scratch.py")],
                capture_output=True, text=True, timeout=300)
            print(r.stdout, flush=True)
            print(r.stderr, file=sys.stderr, flush=True)
            if r.returncode != 0:
                summary["error"] = "start_scratch failed"
                return summary
            if not actions.get_paused(self.client):
                actions.set_paused(self.client, True,
                                   send_space=False)
            summary["census"] = self.census()
            setup = self.setup_pin()
            summary.update(setup)
            # Pick a free site (clothier: the one site; forge:
            # fall back to the alt site if the first is blocked).
            site = self.cfg["site"]
            if not self.site_free(site):
                if self.cfg["kind"] == "forge" and self.site_free(
                        FORGE_ALT_SITE):
                    site = FORGE_ALT_SITE
                    summary["site_fell_back_to"] = list(site)
                else:
                    summary["error"] = (
                        f"site {list(site)} not free on pristine "
                        "fort")
                    return summary
            summary["site_used"] = list(site)
            self.cfg["site"] = site
            s = self.collect()
            t_place = s.get("tick")
            holder0 = next((c for c in s["citizen_list"]
                            if c.get("id") == self.holder_id), None)
            summary["tick_place"] = t_place
            summary["holder_pos_at_place"] = (
                (holder0 or {}).get("pos"))
            summary["holder_job_at_place"] = (
                ((holder0 or {}).get("job") or {}).get("type")
                if isinstance((holder0 or {}).get("job"), dict)
                else None)
            slot = self.run_build_thread(self.cfg["kind"], site)
            summary["build_thread_started"] = True
            boxes = [self.cfg["pin"]] + [
                b for b in GENERIC_BOXES
                if list(b) != list(self.cfg["pin"])]
            suspended: set[int] = set()
            executed: set[int] = set()
            claimed = arrived = done = None
            guard = None
            guard_done = not self.cfg.get("guard_only")
            t0 = time.monotonic()
            n_polls = 0
            while time.monotonic() - t0 < WALL_CAP_S:
                self.ensure_running()
                state = self.collect()
                ev = self.ev_from_state(state)
                ev["step"] = "poll"
                n_polls += 1
                tick = ev["tick"]
                # Holder-first suspends, live rule, each poll.
                cmap = ({self.holder_id: set(suspended)}
                        if suspended else {})
                try:
                    decisions = self.evaluate_cba(state, cmap)
                except Exception as exc:  # noqa: BLE001 - log only
                    decisions = []
                    self.log({"step": "cba_failed",
                              "error": str(exc)[:200]})
                ev["cba"] = [{"action": d["action"],
                              "kwargs": d["kwargs"],
                              "reason": d["reason"]}
                             for d in decisions]
                for d in decisions:
                    if d["action"] != "suspend_job":
                        continue
                    jid = d["kwargs"]["job_id"]
                    if jid in executed:
                        continue
                    try:
                        rr = actions.suspend_job(
                            self.client, jid, d["kwargs"]["unit"])
                        executed.add(jid)
                        suspended.add(jid)
                        ev.setdefault("executed_suspends", []).append(
                            {"job_id": jid, "ok": rr.ok})
                    except Exception as exc:  # noqa: BLE001
                        self.log({"step": "suspend_failed",
                                  "job_id": jid,
                                  "error": str(exc)[:200]})
                self.log(ev)
                # Keep the gather chain going while the build runs,
                # so the holder stays busy for the firing window.
                if ev["gp_unassigned"] < 40:
                    self.designate_next_box(boxes)
                if ev["building_id"] is not None and not guard_done:
                    guard = self.guard_check()
                    summary["vg34"] = guard
                    guard_done = True
                    if self.cfg.get("guard_only"):
                        break
                if (claimed is None and ev["cjob_worker"] is not None):
                    claimed = {"tick": tick,
                               "worker": ev["cjob_worker"],
                               "holder_pos": ev["holder_pos"],
                               "dist_cheb": ev["dist_cheb"],
                               "dist_manh": ev["dist_manh"]}
                    self.log({"step": "claimed", **claimed})
                if (claimed is not None and arrived is None
                        and ev["dist_cheb"] is not None
                        and ev["dist_cheb"] <= 2):
                    arrived = {"tick": tick,
                               "holder_pos": ev["holder_pos"]}
                    self.log({"step": "arrived", **arrived})
                if (ev["building_id"] is not None
                        and ev["cjob_id"] is None
                        and ev["stage"] in (2, 3)):
                    done = {"tick": tick, "stage": ev["stage"],
                            "holder_pos": ev["holder_pos"]}
                    self.log({"step": "done", **done})
                    break
                if tick is not None and t_place is not None \
                        and tick - t_place > TICK_CAP:
                    self.log({"step": "tick_cap",
                              "ticks": tick - t_place})
                    break
                if not slot["thread"].is_alive() and done is None:
                    # Build thread returned (ok or timeout) but
                    # the poll has not seen completion: keep
                    # watching — the thread's verdict is recorded
                    # below; the game may still be building past
                    # the 15k budget (that is the point).
                    pass
                time.sleep(POLL_SLEEP_S)
            summary["polls"] = n_polls
            summary["tick_claim"] = (claimed or {}).get("tick")
            summary["tick_arrive"] = (arrived or {}).get("tick")
            summary["tick_done"] = (done or {}).get("tick")
            summary["claimed"] = claimed
            summary["arrived"] = arrived
            summary["done"] = done
            if t_place is not None:
                if claimed:
                    summary["claim_ticks"] = claimed["tick"] - t_place
                if claimed and arrived:
                    summary["walk_ticks"] = (arrived["tick"]
                                            - claimed["tick"])
                if arrived and done:
                    summary["build_ticks"] = (done["tick"]
                                             - arrived["tick"])
                if done:
                    summary["total_ticks"] = done["tick"] - t_place
                if claimed and done:
                    summary["claim_to_done_ticks"] = (
                        done["tick"] - claimed["tick"])
            slot["thread"].join(timeout=120)
            res = slot.get("result")
            if res is not None:
                summary["build_thread"] = {
                    "ok": res.ok, "error_kind": res.error_kind,
                    "reason": res.reason,
                    "ticks_elapsed": (res.detail or {}).get(
                        "ticks_elapsed"),
                    "tick_budget": (res.detail or {}).get(
                        "tick_budget")}
            elif "error" in slot:
                summary["build_thread"] = {"error": slot["error"]}
            else:
                summary["build_thread"] = {
                    "note": "thread still alive at join timeout"}
        except Exception as exc:  # noqa: BLE001 - run failed, record
            summary["error"] = repr(exc)
            self.log({"step": "run_failed", "error": repr(exc)})
        finally:
            try:
                actions.set_paused(self.client, True,
                                   send_space=False)
            except Exception:  # noqa: BLE001 - best effort
                pass
            for labor in self.enabled_labors:
                try:
                    actions.labor_toggle(self.client, self.holder_id,
                                         labor, False)
                except Exception:  # noqa: BLE001 - best effort
                    pass
            self.log({"step": "run_summary", **summary})
        with open(self.summary_path, "w") as f:
            json.dump(summary, f, indent=2, default=str)
        with open(HERE / "runs-summary.jsonl", "a") as f:
            f.write(json.dumps(summary, default=str) + "\n")
        print("SUMMARY " + self.tag + " "
              + json.dumps(summary, default=str), flush=True)
        return summary


def main() -> int:
    tags = sys.argv[1:]
    if not tags:
        tags = ["G-VG34", "C-NEAR", "C-FAR-NW", "C-MID",
                "C-FAR-NE", "F-NEAR", "F-FAR-NW"]
    bad = [t for t in tags if t not in RUNS]
    if bad:
        print(f"unknown runs: {bad} (want {sorted(RUNS)})",
              file=sys.stderr)
        return 2
    rc = 0
    for tag in tags:
        run = Run(tag, dict(RUNS[tag]))
        s = run.run()
        if s.get("error"):
            rc = 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

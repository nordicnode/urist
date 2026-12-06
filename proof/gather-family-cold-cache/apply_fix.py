"""Apply the gather cold-cache route fix (one exact replacement)."""
import sys

path = "/home/mikey/urist-worktrees/gather-family-cold-cache/src/dfagent_harness/server/routes_observe.py"
old = """        if ctx.daemon is not None:
            _flood = getattr(ctx.daemon, "_flood_detection", None)
            if isinstance(_flood, dict):
                state["flood"] = _flood
            _flood_plan = getattr(ctx.daemon, "_flood_plan", None)
            if isinstance(_flood_plan, dict):
                state["flood_plan"] = _flood_plan
        snap = assembler.assemble(
"""
new = """        if ctx.daemon is not None:
            _flood = getattr(ctx.daemon, "_flood_detection", None)
            if isinstance(_flood, dict):
                state["flood"] = _flood
            _flood_plan = getattr(ctx.daemon, "_flood_plan", None)
            if isinstance(_flood_plan, dict):
                state["flood_plan"] = _flood_plan
        # Gather box (cold-cache, loop-paused): the daemon's
        # _gather_box is warmed only inside the planner tick
        # (fc19146), so with the loop paused (m1_driver mode) it
        # stays None for the whole run and the snapshot never
        # carries the gather family or the Gather line (A/B
        # 2026-12-05: absent in snap0 AND all 5 tick snapshots;
        # both arms' journals show zero gather_box_diag rows).
        # Derive once here from the just-collected state when the
        # loop is paused — the fc19146 warm-up, at the route
        # instead of the tick. One derivation per fetch (each fetch
        # is one decision tick in driver mode); the derivation sets
        # _gather_brewable_unmarked itself and journals a
        # gather_box_diag row. Never derived when the loop is
        # running — the tick owns the one derivation per tick, and
        # a pre-first-tick peek keeps today's cold read (the tick
        # warms it moments later). A failure leaves the cache cold:
        # no family, never a guessed box. paused_read: the probe is
        # a world-state read, so it runs verified-paused like the
        # collect (the route's collect already restored the entry
        # pause state, so the derivation re-verifies it).
        if ctx.daemon is not None and getattr(
                ctx.daemon, "_loop_paused", False):
            try:
                _derive = getattr(ctx.daemon, "_derive_gather_box",
                                  None)
                if callable(_derive):
                    with ctx.rpc_lock:
                        ctx.daemon._gather_box = paused_read(
                            ctx.client, lambda: _derive(state))
            except Exception:  # noqa: BLE001 - cold cache stands
                pass
        snap = assembler.assemble(
"""
src = open(path).read()
count = src.count(old)
assert count == 1, f"anchor occurs {count} times, expected 1"
open(path, "w").write(src.replace(old, new))
print("patched routes_observe.py")

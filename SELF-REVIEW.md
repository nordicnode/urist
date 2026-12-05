# Self-review — affordance farm light from live state (pre-push gate, 2026-12-05)

Change: `affordances._farm_light` (new) + `_farm`'s no-plan branch;
`affordance_items` takes `surface_z`; `assembler._affordances` /
`_affordances_compact` take it; the assembler falls back to
`spatial.ground_building_z` over the state's own building list when the
caller's surface_z is None; 12 new tests; the assembler token pin moves
1465 → 1490 (+25, documented in place).

Why: the fixed-baseline A/B's dominant failure. With the planner loop
paused (the arm configuration and the HTTP snapshot route) no season
plan exists, so the farm family was omitted — and the treatment arm's
model proposed MUSHROOM_HELMET_PLUMP on sunlit plots twice, both
refused. The A/B verdict queued this fix with its live proof.

## Critic pass (not author)

1. **Truth, not a guess.** The plot's z against the fort's surface is
   the one light signal the collect already carries (buildings.lua's
   FarmPlot z; LP-10/VG-53 define surface as the highest corroborated
   building z). A plot at or above the surface is sunlit; below it is
   underground. The biome half of the action's check (which
   above-ground crops a tile supports) is NOT derivable from the
   collect, so the family does not claim it: the detail names the
   constraint and the action's own probe stays the backstop. The
   family is deliberately NOT marked BLOCKED on an all-above-ground
   fort — an above-ground crop can still be valid there, and a
   BLOCKED line promises failure.
2. **Unknown never becomes a verdict.** No surface_z → omit; unreadable
   building list → omit (never "no farm plot"); a plot with a missing
   `crop_index` is skipped, never read as fallow (buildings.lua's
   contract); a missing z is skipped; planted plots (crop_index >= 0)
   are skipped; no fallow plot known → omit.
3. **The paused-loop path is the point.** The route's surface_z comes
   from the areas cache, which is empty without a planner tick. The
   fallback derives it from the state's own building list via
   `ground_building_z` — no probe, no pause, same definition the areas
   use. A readable list with no FarmPlot yields the build step; an
   unreadable list yields nothing.
4. **The daemon's empty plan.** The route passes the cached
   `_farm_plan`, which can be `{}` (the planner found nothing to
   plant). `{}` is treated as no plan CONTENT, so the light line still
   renders — otherwise the fix would vanish on exactly the daemon
   route it was built for. A non-empty plan still wins unchanged
   (crop named / plan's own why).
5. **One mechanism.** One `_farm`, one `_farm_light`; the renderer and
   the other families are untouched; no new catalog prose.
6. **Cost is honest.** +25 tokens on the assembler fixture pin
   (1465 → 1490), explained at the pin. Catalog untouched.

## Verification

- Offline suite (AGENTS.md invocation, worktree): see the HANDOVER
  entry's gate line; ruff clean.
- Live before/after, same pristine fort (337-04-08, 5 fallow plots at
  z 65, surface 65), same tick, two daemons:
  - main (merged layer): the Affordances section has **no farm line**.
  - this branch: `farm: all 5 fallow plot(s) are above ground (sunlit)
    — only above-ground crops can be planted there; underground crops
    (plump helmets, …) need a plot below the surface (build_farm_plot
    underground)`.
  Saved at /tmp/farm_before.json, /tmp/farm_fix.json,
  /tmp/farm_ab.txt.

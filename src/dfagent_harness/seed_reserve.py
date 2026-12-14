"""Seed reserve policy (R2-21 remainder3, FARMING_PLAN 5.2).

The harness keeps a seed reserve per grown crop: enough seeds
to replant every plot tile growing that crop, plus a bank.
Reserve = plot tiles of that crop + 5 bank seeds. Cooking a
plant destroys its seed return (brewing returns the seed), so
a crop at or below its reserve must not be cooked — the
kitchen exclusion is the lever, and the planner's K3 clear
rule must not lift that ban while the reserve is still
breached. Seeds themselves are already cook-banned by the
vanilla kitchen defaults (110 Cook-on-SEEDS rows, live
2026-12-01); this module protects the plant half.

Pure logic over the planner summary: by_material SEEDS/PLANT
rows (material PLANT:<crop>:SEED / PLANT:<crop>:STRUCTURAL,
live Zokunthob 1052-02-08: RYE seeds 10, RYE plant 104,
plot #5 3x3 crop RYE) plus the buildings list (FarmPlot
crop + x1..y2 extents). Malformed rows are skipped, never
guessed; a crop with no plot has no reserve (nothing to
replant), and a crop with a plot but no seed row reads
seeds=0 — the breach is real, not unknown, because
by_material carries every usable SEEDS stack.
"""
from __future__ import annotations

from typing import Any

#: Bank seeds kept beyond one full replanting (FARMING_PLAN
#: 5.2: "plot tiles of that crop + 5 bank seeds").
BANK_SEEDS = 5


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _crop_of(material: Any, suffix: str) -> str | None:
    if not isinstance(material, str):
        return None
    parts = material.split(":")
    if len(parts) != 3 or parts[0] != "PLANT" \
            or parts[2] != suffix or not parts[1]:
        return None
    return parts[1]


def seed_reserve_rows(summary: Any) -> list[dict[str, Any]]:
    """One row per crop a built farm plot is growing.

    {crop, tiles, reserve, seeds, plant_units, breached}
    sorted by crop. breached = seeds <= reserve (at the
    reserve the next planting spends the bank; below it the
    plot cannot even be replanted in full).
    """
    if not isinstance(summary, dict):
        return []
    buildings = summary.get("buildings")
    if not isinstance(buildings, list):
        return []
    tiles_by_crop: dict[str, int] = {}
    for b in buildings:
        if not isinstance(b, dict) \
                or b.get("type") != "FarmPlot" \
                or b.get("construction_stage") not in (None, 3):
            continue
        crop = b.get("crop")
        if not isinstance(crop, str) or not crop:
            continue
        if not all(_is_int(b.get(k))
                   for k in ("x1", "x2", "y1", "y2")):
            continue
        tiles = ((b["x2"] - b["x1"] + 1)
                 * (b["y2"] - b["y1"] + 1))
        if tiles <= 0:
            continue
        tiles_by_crop[crop] = tiles_by_crop.get(crop, 0) + tiles
    if not tiles_by_crop:
        return []
    seeds: dict[str, int] = {}
    plants: dict[str, int] = {}
    edible: dict[str, bool] = {}
    by_material = summary.get("by_material")
    if isinstance(by_material, list):
        for e in by_material:
            if not isinstance(e, dict) \
                    or not _is_int(e.get("units")):
                continue
            if e.get("type") == "SEEDS":
                crop = _crop_of(e.get("material"), "SEED")
                if crop is not None:
                    seeds[crop] = seeds.get(crop, 0) + e["units"]
            elif e.get("type") == "PLANT":
                crop = _crop_of(e.get("material"), "STRUCTURAL")
                if crop is not None:
                    plants[crop] = plants.get(crop, 0) + e["units"]
                    if e.get("edible") is True:
                        edible[crop] = True
    rows = []
    for crop in sorted(tiles_by_crop):
        tiles = tiles_by_crop[crop]
        reserve = tiles + BANK_SEEDS
        have = seeds.get(crop, 0)
        rows.append({
            "crop": crop, "tiles": tiles, "reserve": reserve,
            "seeds": have,
            "plant_units": plants.get(crop, 0),
            "edible": edible.get(crop, False),
            "breached": have <= reserve,
        })
    return rows


def breached_crops(summary: Any) -> dict[str, dict[str, Any]]:
    """{crop: row} for crops at/below reserve with plant stock
    a kitchen could cook (no plant stock = nothing to ban)."""
    return {r["crop"]: r for r in seed_reserve_rows(summary)
            if r["breached"] and r["plant_units"] > 0}

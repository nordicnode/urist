# valuation-fixes — VG-2/3/4/6

Branch `track/valuation-fixes` off main `c60c2b7`. VM only; no
DF/daemon/scratch started (per task), no merge/push. Live
re-proof is therefore OWED before these gaps close in the
register — this track is code + offline proof only.

## VG-2 estimator double-count — fixed

Live 2026-11-29: `getItemBaseValue` includes material (copper
pick 44 = 22x2, iron pick 220 = 22x10); `estimate_value`
multiplied by `material_value` again. Now a probe `base_value`
is priced as-is (quality/decorations/stack still apply);
only a `BASE_VALUES` table base (pure form) is multiplied by
`material_value`. Fixtures corrected to live shape (copper
goblet base 20, not 10) in test_valuation + test_daemon —
the old fixture encoded the wrong assumption (gate rule).

## VG-3 material_value None / labels — fixed

Root: df.material's field is `material_value`, not `value`
(verified offline: `strings libdfhack.so` has
`material_value` in the df.material field list next to
state_name/state_adj, and no bare `value` field anywhere).
Probe now reads `decoded.material.material_value` (fallback
`.value`) for items and decorations, via one `mat_value()`
helper. Estimator also no longer needs material_value on the
probe-base path, so `value_match` revives even if a record's
material value is unreadable. Labels: `material_kind` maps
metal inorganic ids to `"metal"` (INORGANIC:IRON was
`"stone"` live).

## VG-4 weight 0 — fixed (Python side)

`calculateWeight` never returns in r8; weight field is whole
units, light goods read 0 (114 refused live). Weight 0 now
counts as 1 per stack in `to_sell_list_goods` (upper-bound
weight => density is a lower bound, never inflated), and
`build_sell_list` does the same for direct callers with the
reason noting the lower bound. Negative weight still refused;
missing weight still refused. Why calculateWeight fails in r8
remains unknown — not guessed at; the field+clamp path is
correct regardless.

## VG-6 sell list refuse/essentials — fixed

- `CORPSEPIECE` added to refuse category (+ base 0);
  `build_sell_list` refuses category `refuse` outright.
- Zero/negative-value goods refused ("Remains" at 0.0).
- Essentials: anvil keep 1, picks keep 2, axes keep 2
  (`ESSENTIAL_RESERVES`, type-aware so a toy axe sells;
  picks/axes told by probe name, both WEAPON subtypes).
  Refused when selling the whole group would leave fewer
  than the keep count in the fort (totals across groups).
- Reserves judged on category TOTAL, not group count:
  selling a group is refused when it would leave the fort
  below reserve (wine offered while drink scarce was the
  per-group flaw). Food and drink totals judged separately
  against the food reserve.
- Goods now carry DF `type` through `to_sell_list_goods`.

Residual, not in scope: seeds have no reserve (`last_seeds`
still always False); per-group semantics mean two surplus
groups can each be offered though selling both would breach
a reserve (same semantics reserves always had — the list is
advice, execution re-checks).

## Tests

- `tests/test_valuation.py tests/test_trading.py`: 227 passed
  (new: VG-2 live pick numbers, material-None estimable,
  metal labels, weight-0 grouping+density, refuse/zero-value,
  essentials+drink live shape, surplus essentials sell,
  reserve-on-total, toy axe, malformed tables for estimate
  inputs and sell-list goods incl. negative/bool/string
  count, bad type/value/weight).
- Daemon sell/trading subset: 11 passed; probe-latency +
  startup-backoff files: 35 passed.
- Ruff clean on all changed Python files.
- No scratch stack was started; nothing to tear down.

## Live proof owed (coordinator, before gap closure)

Re-run item-values probe on a fort: material_value non-None,
value_match True for plain goods, iron labelled metal, light
goods in sell list, no refuse/anvil/last-picks/wine-under-
reserve offered.

# vg6-live — VG-6 sell-list reserve guard live re-proof

Base: main `5c381a6`. Branch `track/vg6-live`, worktree
`~/workspace/df-agent-harness-worktrees/vg6-live`. VM only;
scratch stack Xvfb :98 / DFHack RPC 5001 / daemon HTTP 8770,
state dir `~/.config/df-agent-harness-scratch-vg6-live`, DF dir
`scratch/m2-embark/df` (main checkout). Main fort Zokunthob
(:99/5000/8766, DF pid 24878 throughout) never touched.
No merge/push/deploy. No code change was needed — no defect
was exposed; this track is the live proof owed by
`proof/valuation-fixes/PROOF.md` for VG-6 (register row VG-6:
sell list offered refuse/corpses, the only anvil, both picks,
and wine at food 0 / drink 25; fix merged `efe4940`).

## Method

Neither scratch fort has a trade depot, so the daemon's
`_derive_sell_list` gate (`trade_possible` False) would skip
the probe by design. The proof therefore runs the exact
sell-list surface the daemon calls, against the paused live
fort, via `proof/vg6-live/probe_vg6.py` (committed beside
this file):

`observe.collect(status/stocks/buildings/caravans)` +
`observe.run_item_values_dump` (probe_item_values.lua, real
IN_PLAY walk) -> `valuation.to_sell_list_goods` ->
`trading.build_sell_list`, twice: with the daemon's
`can_trade is not False` filter (headline list, exactly what
`_derive_sell_list` builds) and unfiltered (shows the guard
reasons for held goods the filter drops).

Before/after control: the same live records and state were
run through the pre-fix modules extracted with
`git show efe4940^:...` (trading/valuation/trade_screen).
Old code on identical live goods is the "before"; current
code is the "after". Scratch daemon ran loop-paused
throughout; both forts stayed paused (probe reads
`pause_state=true`, tick unchanged across legs).

## Leg A — Udibendok copy (`vg6-region5`, natural fort)

Fresh copy of `region5-00243-12-18`, loaded paused
243-12-18, 6 citizens (reload guard: drink 18, food 281;
sell-list category totals from the probe: drink 18, food 15,
refuse 151 units). Probe: 3,099 records in 48.0 s, 266 goods.
Reserve = 60 (5/dwarf floor + season extra, 6 citizens).

Current daemon-filtered list: 102 goods offered, 87 refused.
Offered refuse groups: **0**. Offered anvil/pick/axe/drink/
food: **none**. Refusal reasons include refuse 69 groups,
zero-value 69, below-reserve 7, essential-axe 2,
essential-anvil 1. Named rows (unfiltered list, guard
reasons verbatim):

- `steel anvil` count 1, value 300 — refused:
  "essential anvil: selling 1 of 1 would leave 0, keep 1"
  (the fort's only anvil).
- `copper pick` count 2, value 88 — refused:
  "essential pick: selling 2 of 2 would leave 0, keep 2"
  (both picks; one is held, `can_trade` False, so the
  daemon filter also drops the group).
- `crundle skeleton` x14, `crundle partial skeleton` x7,
  named dwarf partial skeletons, `pond turtle shell` x41,
  `hamster Remains` x7 and 64 more refuse groups
  (CORPSE 56 records, CORPSEPIECE 66, REMAINS 29) — all
  refused: "refuse: corpses and body parts are never sold"
  + "zero value: nothing to gain selling it".
- `dwarven wine [16]` + `[2]` (drink total 18) — refused:
  "below the reserve (selling 16 of 18 drink would leave 2,
  reserve 60)"; food groups likewise (15 total).

Old code, same records, daemon filter: 87 offered including
**47 refuse groups and the sole steel anvil**. Unfiltered
old also offers both copper picks. Surplus control: axes
total 6 (copper 4 + bismuth bronze 1 + steel 1); unfiltered
current offers all three axe groups (selling the copper 4
leaves the keep-2), so the guard is a reserve, not a ban.
Daemon-filtered, the copper axes are held (`can_trade`
False) and dropped, leaving axe total 2, so the two single
axes are essential-refused there — the filter only ever
makes the guard stricter.

## Leg B — clean base copy (`vg6-clean`, embark essentials)

Fresh copy of `saves-clean/region2-00125-04-01-clean`,
loaded paused 125-04-01, 7 citizens, drink 38, food 32,
refuse 82 units (wildlife Remains). Probe: 656 records in
10.0 s, 110 goods. Reserve = 70.

Current daemon-filtered: 23 offered, 37 refused; offered
refuse/anvil/pick/axe/drink/food: **none**. Guard reasons:
`iron anvil` x1 value 100 "essential anvil: selling 1 of 1
would leave 0, keep 1"; `copper pick` x2 "essential pick:
selling 2 of 2 would leave 0, keep 2"; `copper battle axe`
x2 "essential axe: ... keep 2"; every drink group (wine/
ale/rum, total 38) and food group (total 32) below-reserve
refused; 9 Remains groups refuse+zero-value refused.
Old code, same records, daemon filter: offers the iron
anvil and 9 Remains groups; unfiltered old also offers both
picks and both axes. (Old drink refusal here is the old
per-group check — every group is under 70 — so leg C is the
drink discriminator.)

## Leg C — manufactured surplus + drink-total discriminator

Precondition manufacture on the leg-B scratch copy, recorded
plainly (not harness behaviour): `dfhack.items.createItem`
steel anvil (id 1458, value 300) and iron pick (id 1459,
value 220) at the fort, then `setStackSize(80)` on the real
`dwarven rum [5]` stack (id 712; description read back
"dwarven rum [80]", value 160, canTrade true). Loose-liquid
createItem was tried first and the game garbage-collects it
(flags removed/garbage_collect, never IN_PLAY), hence the
stack edit. Drink total becomes 113, food stays 32.

Current: `dwarven rum [80]` refused — "below the reserve
(selling 80 of 113 drink would leave 33, reserve 70)".
Old code offers it (group 80 > reserve 70 was its only
check — the exact VG-6 wine shape). Surplus controls pass:
both anvils offered (total 2, selling 1 leaves keep-1),
iron pick offered unfiltered (total 3), copper pick group
still refused ("selling 2 of 3 would leave 1, keep 2"),
small drink groups offered as genuine surplus (selling
10 of 113 leaves 103). Food still all refused (32 < 70).

## Valuation cluster side-evidence (VG-2/3/4, same probes)

Not this track's bar, recorded because the same live probe
settles the owed re-proof lines in valuation-fixes PROOF:
material_value non-null on 2,953/3,099 records (leg A) and
572/656 (leg B) — was 0/3,132; value_match True 2,849 /
False 250 / None 0 (leg A), 633/23/0 (leg B) — was None
everywhere; copper pick base_value 44 = value 44,
material_value 2 (no double-count; iron pick 220/220,
material_value 10); steel anvil material INORGANIC:STEEL
labelled metal-side, value 300 = base 300. Weight-0 records
2,461 (leg A): no weight refusals in either sell list, and
light goods (gloves, mittens, socks, seeds) are offered at
clamped weight instead of the 114 live refusals of VG-4.
Coordinator may use this for VG-2/3/4 closure; register
flips are the coordinator's.

## Tests

- Focused: `tests/test_valuation.py tests/test_trading.py`
  — 246 passed.
- Full offline suite (exact AGENTS.md invocation):
  8365 passed, 2 skipped, 13 deselected, 1927 subtests;
  8 failures all in tests/test_install_supervisor.py
  TestInstallSupervisorStep2 — the known worktree-environment
  failures (same 8 pass in the main checkout, verified this
  track: 8 passed), unrelated to this proof-only change.
- Ruff clean on `proof/vg6-live/probe_vg6.py` and the
  valuation/trading modules.
- Self-review: proof-only change (PROOF + probe script +
  HANDOVER line); probe script is scratch-only (RPC 5001
  hardcoded), reads paused state, writes only its JSON
  outputs; old-module extraction is read-only `git show`.
  No production code touched, so no new untrusted-input
  surface.

## Teardown

Stack recorded (`stack.json` in the state dir; final pids
daemon 31668, DF 32104 after the leg-B reload, Xvfb 31509;
leg-A DF pid 31539 was killed by reload_fort.py, which
verified it left main DF 24878 alone).
`teardown_scratch.py teardown` rc 0 ("stack 'vg6-live' is
DOWN (all pids gone, ports free)"), `check` rc 0. Ports
5001/8770 free, :98 socket gone (only X99 remains), main
DF pid 24878 still running.

Verdict: VG-6 live-proved on the uniform bar — refuse/
corpses, sole anvil, both picks (and both axes), and
drink/food under reserve are no longer offered, with
old-code before/after on identical live goods and surplus
controls showing the guard is a reserve, not a ban.
VG-6 closable pending coordinator gate.

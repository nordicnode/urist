# Live proof — build_farm_plot catalog names PLANT as the farming labor

Scratch stack, own everything; live S2 never touched: Xvfb :97
(pid 2225275), RPC 5007, HTTP 8799, state dir
/tmp/build-farm-plot-plant/state, DF copy
scratch/build-farm-plot-plant/df (copied from the
labor-toggle-catalog-plant scratch copy, which already carries
`dfhack-config/remote-server.json` port 5007), pristine A/B save
gen2-region7-00332-0-00337-04-08. Daemon from this worktree's code
(cmdline-verified: `.../build-farm-plot-plant/scripts/dfh.py
daemon --port 8799 --df-port 5007 --display :97 --state-dir
/tmp/build-farm-plot-plant/state --no-auth`), loop paused.

## Fort load

M\u00f6rulethad, 337-04-08 (tick 109713), paused: True,
focus: dwarfmode/Default, 32 citizens — identical to the A/B
pre-run state (GUARD 1 OK). Snapshot text: "drink and food stocks
are holding". Game re-checked paused (True) via RPC after the
catalog reads.

## Served catalog (as the model reads it)

GET /v1/catalog/build_farm_plot (full response in
catalog-build-farm-plot.json); the constraint reads:

> A farm plot needs soil (or muddied stone) and a dwarf with the
> Farming labor (The farming labor is PLANT, not FARMING or
> FARMER \u2014 the UI calls it 'Farming'; FARMING/FARMER fail with
> 'unknown labor'.). The build result names the site's
> soil/light/biome summary: all-soil + all-light grows
> above-ground crops, all-soil + all-dark grows subterranean crops
> (plump helmets). A plot on a soil layer yields 75% less (poor
> soil); muddied stone yields full. Set the crop afterwards with
> set_farm_crop \u2014 a plot with no crop set grows nothing.

GET /v1/catalog likewise names PLANT in the build_farm_plot
entry (full response in catalog-full.json): 31 actions, no
omissions.

## Sizes (re-measured 2026-12-06)

Compact driver catalog 43,516 chars (cap 43,600), live catalog
37,561 (pin 37,600), omitted [] both. The note is 123 chars but
128 serialized (its em dash escapes as \u2014 in JSON), so one
+100 step to 43,500 still breaches by 16 \u2014 the driver cap
moved two +100 steps, 43400 -> 43600; the live pin moved one
+100 step, 37500 -> 37600. Before the cap move the compactor
dropped unlock_door (driver read 42,933 with omitted
['unlock_door']), which is how the two-step move was caught.

## Scratch build_farm_plot action

Not re-run: the change touches catalog text + the caps only,
never the action path. build_farm_plot itself is proven live by
the S2 fort (its plots exist and grow crops) and by the
postcondition/eval tests in the offline suite.

## Cleanup

Scratch daemon (pid 2226301) SIGTERMed (dfh.py stop reported
"no daemon running" \u2014 no pid file in the scratch state dir \u2014
so the pid was signalled directly, per AGENTS.md); scratch DF
(pid 2225280, cwd-confirmed
`.../build-farm-plot-plant/scratch/build-farm-plot-plant/df`)
SIGKILLed; Xvfb :97 (pid 2225275) stopped; port 8799 free.
Live DF (pid 2132383) alive and live daemon healthy afterwards
(health ok:true, df_reachable:true). Note: the live daemon's pid
changed during this track's window (2221057 -> 2229841, restarted
~21:40) \u2014 not by this track (no signal was ever sent to it,
and the dfh.py stop above touched only the scratch state dir);
live is healthy on the new pid.

# Live proof — labor_toggle catalog names PLANT as the farming labor

Scratch stack, own everything; live S2 never touched: Xvfb :97,
RPC 5007, HTTP 8799, state dir /tmp/labor-toggle-catalog-plant/state,
DF copy scratch/labor-toggle-catalog-plant/df (from the
labor-toggle-stale-names farm), pristine A/B save
gen2-region7-00332-0-00337-04-08. Daemon from this worktree's code
(cmdline: .../labor-toggle-catalog-plant/scripts/dfh.py daemon
--port 8799 --df-port 5007 --display :97 --no-auth), loop paused.

## Fort load

dwarfmode/Default, 337-04-08, paused, 32 citizens, drink 828,
food 59, wood 199 — identical to the A/B pre-run state (GUARD 1 OK).
Game re-checked paused (True) after the catalog reads.

## Served catalog (as the model reads it)

GET /v1/catalog/labor_toggle (full response in
catalog-labor-toggle.json); the labor param reads:

> A labor name, e.g. MINER, CARPENTER, MASON, BREWER, CUTWOOD,
> HERBALIST. (The plant-gathering labor is HERBALIST, not
> PLANT_GATHERER — the catalog wrongly listed PLANT_GATHERER until
> 2026-11-26, and the model's attempt failed with 'unknown labor'.)
> (The farming labor is PLANT, not FARMING or FARMER — the UI calls
> it 'Farming'; FARMING/FARMER fail with 'unknown labor'.)

GET /v1/catalog likewise names PLANT (full response in
catalog-full.json): 31 actions, no omissions.

## Sizes (re-measured 2026-12-06)

Compact driver catalog 43,388 chars (cap 43,400), live catalog
37,433 (pin 37,500), omitted [] both. At origin/main 5355be9 the
driver sat at 43,260/43,300 — 40 chars of headroom — so the note
had to be tightened AND the cap re-measured one +100 step (see
STATE.md); the first full-note draft breached the cap and the
compactor dropped unlock_door (4 suite failures), which is how the
tightening was caught.

## Scratch labor_toggle PLANT call

Not re-run: the change touches catalog text + the cap only, never
the action path. The PLANT call is already proven by the
labor-toggle-stale-names track (proof/labor-toggle-stale-names/:
Tirist Rigothnoton / Kib Rakustzim PLANT ok=True, verified on
re-read).

## Cleanup

Scratch daemon (pid 2210130) stopped via dfh.py stop; scratch DF
(pid 2208955, cwd-confirmed) SIGKILLed; Xvfb :97 (pid 2208923)
stopped. Live DF (pid 2132383) and live daemon (RPC 5000 / HTTP
8766) verified healthy afterwards (health ok:true,
df_reachable:true). Scratch DF copy + save remain under
scratch/labor-toggle-catalog-plant/ (gitignored).

# STATE — labor_toggle stale citizen names (investigation)

Branch `track/labor-toggle-stale-names`, from origin/main `69657e1`.
No code change. This track STOPPED at step 1, per the brief's stop
condition: the reproduction does not show stale names as the cause.

## Verdict (one line)

The affordance Arm A `labor_toggle` 3/4 ok=0 was NOT stale citizen
names. All three failures are **unknown labor tokens** — the model
proposed `FARMING` / `FARMER`, which are not `df.unit_labor` names.
The farming labor is `PLANT`. Every citizen name in those calls
resolved fine.

## Evidence 1 — the A/B run logs (re-read, not re-asserted)

`labor_toggle` calls across all five affordance run logs
(`/tmp/sa_armA_run.jsonl`, `sa_armA_fixed.jsonl`, `sa_armA2d.jsonl`,
`sa_armB_run.jsonl`, `sa_armB2.jsonl` — full records in
`proof/labor-toggle-stale-names/ab-labor-toggle-records.json`):

| log | calls | ok | failures (reason verbatim) |
|---|---|---|---|
| sa_armA_run (first A/B, Arm A) | 4 | 1 | 3x `(lua command):426: unknown labor: FARMING` (Kib Rakustzim, Aban Godensat), `unknown labor: FARMER` (Obok Sholididen) |
| sa_armA_fixed | 2 | 0 | 2x `unknown labor: FARMING` (Tirist Rigòthnóton) |
| sa_armA2d (re-run Arm A) | 1 | 1 | — (Kib Rakustzim / BREWER ok) |
| sa_armB_run, sa_armB2 | 0 | — | — |

Total: 7 calls, 2 ok, **5 ok=0 — all five `unknown labor`, zero
name failures**. The "3/4" in the brief is the sa_armA_run arm
exactly (4 calls, 3 fail) — but the reasons name the labor, never
the citizen. A name failure would read `no citizen matching ...`
(`labor_toggle`'s precondition) or Lua `no such citizen`; neither
string appears in any labor_toggle record.

Where the model got `FARMING`: not from the snapshot. The A/B
snapshot JSONs contain zero occurrences of `FARMING`/`FARMER`
(`sa_armA2_snap0.json`, `sa_armA_fixed_snap.json`); the assembled
snapshot text shows the citizen names exactly as the model used
them ("Kib Rakustzim", "Tirist Rigòthnóton") and never shows a
`FARMING` labor. The model invented the token from DF knowledge —
the in-game UI calls it "Farming". Two traps feed the guess:
`profession_types` in the live enum fixture contains `FARMER` (a
profession, not a labor), and the catalog's `labor_toggle` entry
lists examples (MINER, CARPENTER, MASON, BREWER, CUTWOOD, HERBALIST)
without ever saying farming is `PLANT` — even though it already
carries the same-class warning for HERBALIST vs PLANT_GATHERER
(fixed 2026-11-26 after a model attempt failed with 'unknown
labor'). `docs/LABOR.md:85` does state it: labor names are the
`df.unit_labor` enum names, 84 of them, including PLANT (farming);
`tests/fixtures/runtime-enums-0.47.05-r8.json` (`unit_labors`, 83
entries) contains PLANT and contains neither FARMING nor FARMER.

## Evidence 2 — scratch reproduction (same fort as the A/B)

Scratch stack, own everything, live S2 untouched: display :103,
RPC 5003, HTTP not needed (direct `labor_toggle` calls — the same
function the daemon route calls), DF copy at
`scratch/labor-toggle-stale-names/df`, pristine A/B save
`gen2-region7-00332-0-00337-04-08` restored from
`~/urist/scratch/snapshot-affordance-layer/pristine-save/`.
Load verified: dwarfmode/Default, 337-04-08, paused, 32 citizens,
drink 828, food 59 — identical to the A/B pre-run state. Full
output in `proof/labor-toggle-stale-names/repro-output.txt`;
script in `proof/labor-toggle-stale-names/lt_repro.py`.

Exact A/B replays (names as the model had them from the snapshot):

- `labor_toggle("Kib Rakustzim", "FARMING", True)` → `_Fail`
  verification `(lua command):426: unknown labor: FARMING`
- `labor_toggle("Aban Godensat", "FARMING", True)` → same
- `labor_toggle("Obok Sholididen", "FARMER", True)` → same, FARMER
- `labor_toggle("Tirist Rigòthnóton", "FARMING", True)` (armA_fixed
  replay) → same

Controls, same names, real token:

- `labor_toggle("Tirist Rigòthnóton", "PLANT", True)` → ok=True,
  verified on re-read (Tirist's labors were `[]`, now `['PLANT']`)
- `labor_toggle("Kib Rakustzim", "PLANT", True)` → ok=True, verified
  on re-read (PLANT added to his labor list)
- Cleanup: PLANT disabled on both, verified off on re-read.

Contrast — what a genuine stale-name failure looks like:

- `labor_toggle("Nobody Here", "PLANT", True)` → `_Fail`
  precondition `no citizen matching 'Nobody Here'`

That is a different kind, a different message, and a failure the
A/B never produced. The names were never the problem: `labor_toggle`
already resolves the name fresh at action time (`_find_citizen` on
a fresh units read before the Lua call — the same shape as the
audit-resume-name fix `9ba60a3`), and the pre-check passed in every
A/B call. A fresh-resolution fix would change nothing here.

## Why "stale names" was a plausible misread

The coordinator's note came from the 3/4 rate, not the reasons.
Also in play: the known same-file sanity mismatch (HANDOVER, from
craft-toggle-no-citizen) — `units.lua` lists citizens with
`isCitizen(u, true)` while `act_labor.lua` matches with sane-only
`isCitizen(u)`, so an insane dwarf passes the pre-check and fails
in Lua with `no such citizen`. That is a real stale-ish name
failure mode, but it is NOT what the A/B logs show (no `no such
citizen` anywhere in the labor_toggle records, and the A/B fort's
targets were live citizens). It remains a latent exposure, worth
the fail-fast the HANDOVER already queues — it is not this bug.

## Follow-ups (for the coordinator — NOT built here, per the brief)

1. **Catalog: name PLANT as the farming labor** (the actual fix
   for the 3/4). The `labor_toggle` catalog entry should say the
   farming labor is `PLANT`, not `FARMING`/`FARMER` — same shape
   as the HERBALIST note already in that entry. This is a
   catalog/docs track, not a toggle-resolution track. Until it
   lands, the affordance A/B re-run (affordance-ab-rerun, started
   2026-12-05 per MEMORY.md) should expect `labor_toggle`
   FARMING failures to recur.
2. **Consider a labor-token guard in `labor_toggle`** (separate
   decision): validate `labor` against the live `df.unit_labor`
   enum (the 83-entry fixture exists) before the Lua call, so a
   bad token fails fast as a precondition naming the valid token
   set — or accept common aliases. Not built here; the current
   Lua error already names the problem, and the brief stops this
   track at the mechanism finding.
3. **Latent**: the insane-dwarf `no such citizen` mismatch above
   (HANDOVER line 170) is still open as a diagnostic gap.

## Scratch cleanup

Scratch DF (pid 2187603, cwd-confirmed) killed by PID; Xvfb :103
(pid 2187555) stopped. Live S2 DF (pid 2132383) and daemon (pid
2175799, :99 / RPC 5000 / HTTP 8766) never touched. The scratch
DF copy and save remain under `scratch/labor-toggle-stale-names/`
(gitignored) for any follow-up re-run.

## Gates

No code change, so no suite/ruff gate is owed by the uniform bar
("any code change, minimum: ..."). The tree is origin/main
`69657e1` plus this STATE.md, SELF-REVIEW.md, and
`proof/labor-toggle-stale-names/`. Pre-push self-review done and
logged in SELF-REVIEW.md (docs/proof only — accuracy of claims
against the cited logs and the live repro output).

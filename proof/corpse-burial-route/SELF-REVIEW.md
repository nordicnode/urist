# Self-review — corpse-burial-route (pre-push gate, critic pass)

Diff re-read as critic. No push/merge by this track.

## Checked

- Untrusted input: `burial.py` every public function is
  malformed-safe (non-dict summary, bool/negative/string
  counts, malformed jobs/orders/buildings/citizens/sites);
  unknown sections abstain (`has_units`/`has_buildings`
  False → no step). `set_coffin_burial` validates
  building_id int/non-bool/≥0, bool flags, refuses
  both-false. Attention/assembler additions degrade to
  no item/no line on failure, never a dead tick/snapshot.
- Anti-loop: need = min(dead, loose corpses); supply caps
  orders; order cap 10; goal_keys per step
  (`burial:order/place/labor/enable:<id>`, held logs
  `burial:*:held`) so failure backoff applies per step.
  Safety net respects blocked goal keys.
- No blind placement: coffin placed only at a verified
  bed site not occupied/claimed; otherwise named held log.
- No silent success: Lua field probes before any write,
  helper read-back, buildings re-read, postcondition
  unverifiable (not pass) when `burial_citizens` absent.
- Drift tables: catalog actions, materials + alternatives,
  postcondition _JOB_SPECS/_QUEUE_JOB_MATERIALS/coverage
  kwargs, suspended-job labor/materials, decision_llm
  domain — all updated; the three drift failures found by
  the focused run were fixed at the table, not the test
  (except ACTION_KWARGS, which is test-owned by design).
- Slab route untouched; burial runs after it (cure before
  prevention at equal tick) and does not name ghosts.

## Findings / risks left open (named, not papered over)

1. UNVERIFIED live mechanics (manager-order dispatch,
   47.x tomb fields, corpse_units fall) — PROOF.md bar
   steps 2–8. If `burial_mode` fields are wrong, the
   enable step fails named every backoff window and
   burial stalls at a built coffin; that is the designed
   failure mode, and the struct dump in step 6 is the fix
   path. Do not merge-claim G1/VG-37 closed until live.
2. `corpse_units` counts all loose corpses (animals,
   hostiles); need caps at dead citizens, but a buried
   citizen + loose goblin corpse + another dead citizen
   with unrecoverable body can order one extra coffin.
   Bounded by supply accounting; acceptable, recorded.
3. Manager unknown (None) orders anyway, matching cook's
   `manager is not False` gate; known-absent holds named.
4. No composed `task:make_coffin` — model route is the
   catalog job + rule; adding a task needs its wait/
   postcondition proof live first.
5. Full offline suite not run (focused sets in PROOF.md);
   coordinator runs the AGENTS.md invocation at merge.

Verdict: ready for coordinator live scratch proof; not
merge-ready as "verified" until PROOF.md steps 1–10 pass.

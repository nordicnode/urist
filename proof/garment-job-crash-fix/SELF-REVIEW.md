# garment-job-crash-fix — SELF-REVIEW (pre-push gate, offline)

Read the full diff as critic. Findings and dispositions:

- Untrusted input: `manager_order_create` item pair now type-
  checked (str/int, bool excluded, >= 0, both-or-neither) with a
  malformed-input test table; `repair_itemdef_jobs` validates the
  Lua report shape (lists of dicts, non-negative int counts,
  bool excluded) and fails closed; Lua helpers validate names/
  ranges before writing. `queue_job` refusal happens before any
  section read or Lua call.
- Error paths: creation refusals are `precondition` (nothing
  written); repair failure/unrepairable never unpauses and never
  raises out of the daemon method; loop pause is in-memory only
  so a restart re-scans instead of inheriting a silent hold.
- Atomicity: act_job product resolution, itemdef refusal, and
  job_items validation all run before the first `df.job:new`.
  act_order subtype-range validation runs before insert (the
  manager_order_next_id increment on a refused create leaves an
  id gap — pre-existing shape for unknown item_type, harmless).
- Duplication: itemdef order types derived from JOB_SPECS
  product_item + MakeWeapon; repair products derived from the
  same specs; no second garment list in Python. The Lua
  ITEMDEF_JOB_TYPES set is a deliberate defense-in-depth copy at
  the layer that creates jobs, keyed by df.job_type lookup (not
  numeric literals).
- Stale docs/comments: garment spec comment updated by the patch;
  manager_order_create docstring still describes MakeWeapon only
  — the refusal reason and code comments cover garments; docstring
  left as the MakeWeapon history record. jobs.lua dead
  MakeShirt/MakeTrousers names flagged in PROOF, not silently
  fixed here (cancel-name matching needs its own live check).
- Tests: every new guard has an offline test; daemon gate tested
  with mocked repair (clean/empty/unrepairable/failure/pending
  unpause/fort-change). Lua scan logic itself is source-guarded
  offline and owes live proof on the scratch copy of save
  341-04-05 (coordinator) — not claimed done here.
- HAL_DECIDER_WORKER.md hunk split out (unrelated wording).
- No scratch stack started; nothing to tear down.

Full offline suite: 7820 passed, 2 skipped, 13 deselected,
1796 subtests (exact AGENTS invocation, DFH_WIKI_DIR=/nonexistent).
Ruff: clean on touched files.

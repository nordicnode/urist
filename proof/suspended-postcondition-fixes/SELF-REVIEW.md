# Self-review — suspended-postcondition-fixes

Pre-push gate read of the full diff as critic (no push from
this track; coordinator merges).

- Untrusted input: citizen/job records are Lua JSON.
  `_current_job_type` requires dict + non-empty str;
  `_patient_reason` validates wound_count via `_is_int`
  (bool rejected), wounds list-only; malformed shapes are in
  the test table and degrade to unknown/no-annotation, never
  raise. Postcondition `_valid_job_id` rejects bool/str ids;
  non-dict job entries are dropped by `_job_list` as before;
  duplicate ids deduplicated in effective counts.
- False-pass audit (LP-7): landed = max(new ids, effective
  delta) cannot pass on a job that was already matching
  before (its id is in before_ids), cannot double-count a
  duplicated entry, and a concurrent same-type queue by
  someone else was already indistinguishable under the delta
  logic — identity is strictly more evidence, not less.
  Partial landings still fail, with the true shortfall.
- False-cause audit (LP-5): patient requires an observed
  `Rest` job, not wounds alone; blocked requires idle or a
  named self-care job — busy-on-work (VG-34) and unreadable
  job types never count; unknown stress/mood never counts.
  `no_able_worker` is not in SUPPRESSIBLE_CAUSES, so a
  hospital job for a sole patient can never be auto-suppressed.
- Duplication: queue_job plain/reaction paths unified behind
  one matcher; dead `_count_jobs_named` removed. The three
  dwarf-side verdict sites share `_blocked_reason` /
  `_dwarf_side_cause`.
- Stale docs: module docstrings updated in both files
  (causes list, LP-7 identity rule); historical integration
  docs (LP-21 diagnosis) left as the record of the time.
- Behaviour change flagged in PROOF.md: blocked-idle +
  able-busy holder now reads queue (None), and probe
  candidates exclude breaking holders.
- Residuals: count-only designation deltas unchanged (no
  identity in state); live proof owed for both fixes;
  full offline suite owed at coordinator gate.

Verdict: no issues found beyond the stated residuals.

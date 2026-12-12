# small-fixes-dec11 — SELF-REVIEW

Re-read the full diff as critic before commit.

- Doc: no present-tense claim of a current HAL producer or of
  producers on Mikey's machine remains; canonical-block
  ownership wording from the patch preserved; Dec 11 status
  (llm qwen4-primary on VM, trial over, his stack stopped)
  stated once at top and in rollback. Historical examples
  labelled. No other doc touched.
- Dead-name fixes are deletions/replacements of names that
  could never match a live df.job_type string; no behaviour
  change except jobs.lua derived garment cancel names gaining
  the material qualifier (the intended fix; inferred, flagged
  in PROOF with the exact live check).
- survival: removing Haul* cannot unsuspend-protect a real job
  (those tokens never occur); StoreItemInStockpile coverage
  unchanged. Comment updated so the rationale does not cite
  dead types.
- industries: fuel need count unchanged for every real job
  (dead names never matched); kiln-fuel gap now explicit
  instead of masked by dead names.
- Guard extension is fail-closed precondition only; named
  orders unaffected (tested per type); act_order.lua already
  range-checks subtypes live. Risk accepted and documented:
  if a type proves bare-safe live, its bare orders are refused
  until the guard entry is dropped — named orders still work.
- New test scans src+scripts only (not tests/proof), has an
  explicit allowlist mechanism with reasons, and would have
  caught every dead name fixed here (verified by construction:
  each fixed collection had >=2 live members).
- No untrusted-input parsing added; no new endpoints; no
  duplicated blocks; malformed-input coverage for the guard
  already exists in test_garment_job_crash (half/negative/
  wrong-type table) and the new types share that code path.
- Not done, stated in PROOF: full offline suite, live checks,
  repair-scan extension. No DF/daemon/scratch started; nothing
  to tear down.

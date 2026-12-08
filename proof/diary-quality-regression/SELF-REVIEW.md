# Self-review — diary-quality-regression

Pre-push gate, re-read as critic:

- Untrusted input: entry text and feed sections are both
  treated as untrusted. `_check_entry_shape` guards body/feed
  types, dwarf names (str only), recent_entries (list of dicts
  with str body). Malformed table in
  `test_malformed_feed_never_crashes_shape_check`.
- False positives chased down during the run:
  - Count lead first rejected numbered events ("four dwarves
    were wounded today") — narrowed to static forms only.
  - Stock lead first rejected material events ("Wood was
    hauled in by Olon") — copula now needs a level value.
  - Bare-count number token first matched any word ("The
    citizens were in the fort") — now a real number word.
  - Stock-change close and named-count lead pass, per the
    re-check 9 fixed entries (125-04-02, 125-06-22).
- Error path: same ValueError as every validator check;
  `write_ai_entry` retries with the message as the correction,
  HAL route GAPs with the message. No new endpoint.
- Duplication: reuses `_split_sentences`, `_dwarf_named`,
  `_name_tokens`, `_as_list`, `_as_dict`. Token-count block
  mirrors the featured check (small, local).
- Stale docs: docs/DIARY.md already states these bars; no doc
  change needed. The validator now enforces a subset.
- Known limits (honest): paraphrased refrains, record-date
  frames, uncertainty disclaimers, and personal-life use in
  prose remain re-check judgement — not mechanically exact.
  Verbatim repeat needs 6+ words; a 5-word refrain passes.
- Suite: 7759 passed, 2 skipped, 13 deselected, 1758 subtests (exact AGENTS.md offline invocation, rc 0)
- Ruff: clean on changed files.
- Scratch: none started (offline path); nothing to tear down.
  Live S2 untouched; no diary cutover; HANDOVER untouched.

# SELF-REVIEW — snapshot-section-starvation

Pre-push self-review gate (AGENTS.md): full diff re-read as critic.

## Findings checked

- **Untrusted input**: `_attention_items` / `_briefing_lines` /
  `_briefing_signature` consume attention dicts built from Lua
  JSON. Non-list items, non-dict items, bool/str priorities,
  non-dict briefings, non-string briefing fields, non-list wiki
  refs, non-dict refs, non-string slugs all degrade without
  raising and without repr-dumping a nested value into the
  snapshot. Pinned by the malformed table in
  `tests/test_snapshot_section_starvation.py`.
  `_snapshot_cache_age_s` validates the cache stamp type
  (bool rejected); unknown age is stale, never fresh.
- **Error paths**: stale snapshot fetch -> fresh collect, or
  retryable 503 `COLLECT_IN_PROGRESS` when a tick holds the
  lock (same code/shape as lock-busy; no `warming` detail, so
  the pre-tick gate stays distinguishable). Stale prompt ->
  503 `NO_SNAPSHOT` (the worker's existing retryable code) with
  `stale` detail. Worker snapshot probe on `NO_SNAPSHOT`:
  retryable snapshot errors keep waiting, non-retryable fail
  the visit fast (same policy as the prompt path). No new
  endpoint; both routes have offline tests.
- **Pre-tick guard (0ce26dc) not regressed**: the warming gate
  keys on cache-None + loop running, untouched; its test file
  passes unchanged. The worker's new snapshot probe cannot
  barge the warming tick because that gate 503s it.
- **Duplication**: one stale-age helper pair in
  `server/helpers.py`, used by both routes; one briefing
  signature helper in the assembler. No copied blocks.
- **Stale comments/docs**: assembler module docstring, fit()
  ladder docstring, `_attention_items` docstring, hal_decider
  fetch docstring, and docs/OBSERVE.md updated to the new
  behaviour. The old "P0/P1 always shown in full" and
  "never-cut core only" claims are gone.
- **Behaviour risks accepted, named**:
  - Attention render cap hides urgent items past 12 (count
    named in the snapshot). The planner/rules still see the
    full list; only the model's render is capped. P0 ranks
    ahead of P1 so survival items are last to be hidden.
  - A snapshot fetch past the 600 s bound pays a fresh collect
    (30-40 s mature fort) or 503s; that is the point — the
    alternative was deciding on a duplicate tick.
  - Fresh-collect restash: the route-assembled snapshot
    (live=False wording, diff_only baselines) becomes the
    cache the prompt route serves until the next tick
    overwrites it. Same wording/shape `_record_snapshot`
    stashes; loop_tick is the planner's current count.
  - NEVER_DROP compact forms can keep a snapshot over target
    when the never-cut floor already is; tens of tokens, by
    design.

## Verdict

No issues found beyond the named, deliberate behaviour changes.

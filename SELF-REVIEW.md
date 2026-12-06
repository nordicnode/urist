# Pre-push self-review — track/live-df-crash-cluster

Reviewer: the authoring agent, re-reading the full diff as a critic
(2026-12-06). Branch `track/live-df-crash-cluster`, base 2bedeaa.
Files: `scripts/supervisor/run_df.py`, `tests/test_supervisor.py`,
`src/dfagent_harness/lua/jobs.lua`, `src/dfagent_harness/daemon.py`,
`src/dfagent_harness/cancel_names.py`, `tests/test_tasks.py`
(comment only), `proof/live-df-crash-cluster/PROOF.md`.

## What the change does

1. **Fix** (`jobs.lua`): `dfhack.job.getName` is no longer called
   anywhere in the harness. The jobs list's `name` field is derived
   in Lua from the job struct (reaction code / job type / first
   job_item's mat_type), mirroring Python's
   `cancel_names._display_name_from_code`. A Make* garment/craft
   job with a material-less item (mat -1) renders "make unknown
   material <noun>".
2. **Durable counting** (`run_df.py` + `test_supervisor.py`):
   `parse_coredump_info`, path-normalized `crash_stack_hash`,
   `record_df_crash` appending one JSON line per DF death to
   `logs/df-crashes.jsonl`, hooked into the watch loop's
   died/replaced branches. Never raises; never blocks a restart.
3. **Docstrings** (`daemon.py`, `cancel_names.py`): the `name`
   field's provenance changed from "live getName" to "derived in
   jobs.lua". No logic change in either file.
4. **Proof** (`PROOF.md`): per-crash stack table (21 live + 7
   scratch, all hash `9cafe43d50bed392`), trigger analysis,
   fix + scratch proof.

## Critic's checks

- **Untrusted input.** `parse_coredump_info` consumes
  `coredumpctl` output (system output, treated as untrusted):
  it returns `(None, [])` on garbage and never raises — covered
  by the garbage-never-raises and no-stack-block tests.
  `record_df_crash` catches all exceptions from the coredumpctl
  call, the parse, and the file append (append failure returns
  None — tested). The Lua derivation operates on DF-provided
  strings (`job_type` enum, `reaction_name`) via `tostring()`
  and is wrapped in `dfh_try`, so a malformed job record yields
  `name = nil`, never a failed section. No new untrusted-input
  surface, no new endpoint.
- **Error paths end the right thing.** A failed derivation
  degrades the name to nil; the cancel matchers (`_job_cancel_names`,
  `_task_job_names`) fall back to the spec-derived names, so a
  failed name read can never crash a tick or misattribute a cancel
  to a guess — it counts as vanished, the pre-existing behavior for
  a missing name. A failed crash-record write never blocks the
  supervisor restart (returns None). A clean `systemctl stop`
  returns 0 before the died/replaced branches, so stops are never
  logged as crashes — verified by reading the `main()` flow.
- **Duplicated blocks.** None introduced. The Lua
  `display_from_code` deliberately mirrors Python's
  `_display_name_from_code` (two languages, one rule); the two
  are kept in step by the live derivation check (§4m: the fixed
  jobs.lua produced 'make unknown material shoes' / 'make unknown
  material crafts' on the real game). The Make* allowlist exists
  once (jobs.lua).
- **Stale comments/docs — one real catch, fixed in review.**
  The jobs.lua header originally claimed the unknown-material form
  was "verified live for MakeCrafts ... and MakeShoes". That is
  false for shoes: its live name is unobservable (calling getName
  on it crashes the DF, §4k), so it is inferred from the craft
  pattern. Fixed to say so explicitly before commit. The
  `test_tasks.py` docstring ("live dfhack.job.getName") was also
  stale — updated to "derived in jobs.lua". `cancel_names.py:60`
  still cites getName, but as a true historical statement (how the
  derivation was verified live 2026-12-05), not a current call —
  intentionally kept.
- **Malformed-input tests.** The crash-record tests cover garbage
  input, a missing stack block, a missing coredumpctl binary, and
  an append failure. The Lua derivation needs no new parser test:
  it is string transforms on enum values, and its output is
  verified live (§4m), which is the stronger bar for this code.
- **The fix's own residual risks (stated, not hidden).**
  (a) The shoes live name is inferred, not observed (§4m); if
  wrong, a shoes cancel reads as "vanished" — graceful, never a
  crash. (b) Shirt/trousers/gloves/helm share the rule by the
  same pattern and are rarely queued; same graceful degradation
  if the pattern ever failed for one. (c) MakeCharcoal/MakeAsh/
  MakeWeapon are deliberately excluded (unverified / specific
  materials) — their cancels fall back to the type-derived name.
  (d) The clean-run duration and the functional cancel check are
  still accumulating when this review was written; PROOF.md §5
  marks them [TO BE FILLED] and the commit must not claim them
  until filled.

## Verification (all 2026-12-06, worktree)

- Full offline suite, exact AGENTS.md invocation: **7114 passed,
  2 skipped, 13 deselected, 1532 subtests** (231.77 s, with the
  fix). Re-run of the three touched test files after the
  comment-only edits: 263 passed, 3 skipped.
- `ruff check` on the touched Python files: clean. (A ruff
  invocation that mistakenly included jobs.lua reported 545
  parse errors — my invocation error, Lua is not Python; the
  file is not ruff-checked.)
- Live on scratch (S2 copy, DF 0.47.05): derivation end-to-end
  with zero getName calls (§4m); craft live form re-confirmed
  by the discriminator (§4l); six scratch reproductions of the
  original crash, all hash `9cafe43d50bed392` (§2b); clean loop
  run with the fixed code in flight since 20:46:16 UTC (§5).

## Verdict (part 1)

No blocking issues. The diff is minimal (one Lua file's name
computation, two docstrings, counting + tests, proof), the
dangerous call is gone rather than guarded, the cancel-matching
behavior is preserved by a verified derivation, and the residual
risks are named in the proof. Ship it once §5's two [TO BE
FILLED] items are completed with the clean-run outcome.

## Addendum — part 2 (2026-12-06, after the clean-run #1 crash)

The part-1 verdict's ship condition was NOT met as written:
clean run #1 did not run clean — it ended at 13:53:45 PT on a
second SIGABRT (viewscreen stack, hash `acdd3608191d23be`,
§4n), with the getName class absent throughout. That crash was
investigated, not papered over: test A reproduced it on demand
(unpause with mat -1 shoes jobs, dead in 15 s), test B proved
the cure (a specific material, 5 min, job completed). Part 2
therefore resolves a specific cloth material at queue time for
the five garment jobs. Review of the part-2 diff, as a critic:

- **Failure mode (the load-bearing choice).** A resolution
  failure is a `_Fail("precondition")` and the queue refuses —
  there is NO fallback to mat -1 anywhere in the path. This is
  correct: falling back would re-create the crashing job. The
  cost is a failed queue (the planner retries next tick), which
  is the same shape as any other precondition failure.
- **Spec-list copy.** `_resolve_job_items` returns the spec's
  fixed list object, and part 2 sets mat_type/mat_index on a
  COPY (`[dict(item) for item in job_items]`). The test
  `test_spec_fixed_list_is_not_mutated` asserts the module-level
  spec still carries -1 after a queue — without the copy, a
  second queue would silently carry the first queue's material
  (and a stocks change could never pick another cloth). The
  copy is shallow per-dict, which is sufficient: the dicts are
  flat (item_type, quantity, mat_type, mat_index).
- **Picker.** `max(units)` over by_material entries with
  `type == resolve_type`, `units > 0`, and a token present.
  Ties resolve to the first entry in stocks order — arbitrary
  but deterministic for a given collect, and any cloth is safe;
  the choice is about stock efficiency, not correctness.
  `by_material` comes from the same stocks read the fail-fast
  already validated, so the picker cannot see a staler world
  than the rest of the action.
- **Lua helper error paths.** `resolve_material.lua` returns
  `{ok=false}` when `dfhack.matinfo.find` returns nil, and the
  caller treats any non-true ok (including a malformed return)
  as a precondition failure. It never calls getName and never
  writes state. One gap, accepted: the helper does not verify
  the token's material is actually CLOTH (matinfo would resolve
  any token) — but the caller only passes tokens from a CLOTH
  by_material entry, so the check would be defense-in-depth
  only; the stocks section is the harness's own collect.
- **Test-fake fidelity.** The fake's `material_tokens` maps
  token → (mat_type, mat_index) with its own indices, and the
  tests assert the SHAPE (top material picked, no -1, no
  act_job call on failure, spec unmutated) — never the live
  world's indices (live pig-tail 422/173 appears only in the
  live verification, not in any fixture). This respects the
  gate rule (fixtures grounded in live-observed values): the
  fixture values are the fake's own, and the live values were
  observed live.
- **Known degradation, restated.** A resolved-material garment
  job's derived name is now type-derived ("make shoes") while
  its live name carries the material — a garment cancel reads
  as "vanished" until the material-qualified live form is
  observed from a natural cancel. This is worse cancel
  attribution than part 1 alone for garments, but part 1 alone
  left the game crashing ~1/hour; a crash rewinds days, a
  misattributed cancel re-queues. The tradeoff is the right
  one, and the proof states it.

## Verification (updated, all 2026-12-06, worktree)

- Full offline suite, exact AGENTS.md invocation, with BOTH
  fixes: **7120 passed, 2 skipped, 13 deselected, 1532
  subtests** (234.90 s). `ruff check` on the touched Python
  files: clean.
- Live on scratch (S2 copy, DF 0.47.05): part-2 resolution
  through the real `queue_job` path (shoes 422/173, 5 min
  unpaused, job completed, re-paused cleanly); clean run #2
  (both fixes) in flight since 22:33:37 UTC, tick 1 done
  22:40:41 UTC, DF alive — duration and cancel-attribution
  outcome are NOT claimed here; they are recorded when the
  run ends (follow-up commit to PROOF.md).

## Verdict (part 2)

Ship it. The second crash was found by the clean run doing
its job, the fix addresses the poison itself (not the call
site), the failure mode refuses rather than re-creating the
crash, and the suite is green with the new tests. The one open
item — clean run #2's duration and cancel-attribution check —
is explicitly in flight, not claimed.

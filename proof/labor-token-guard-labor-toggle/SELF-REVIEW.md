# SELF-REVIEW — labor-token-guard-labor-toggle (re-verification)

Reviewer role: critic, not author. Diff reviewed in full:
two new files only (`proof/labor-token-guard-labor-toggle/
PROOF.md`, `SELF-REVIEW.md`) — **no code, test, or doc change**.
Branch base: `origin/main` 202954d.

## What was checked

1. **The "already implemented" claim.** Verified, not assumed:
   `git log -S _validate_labor_token` → only 003f258, which is
   an ancestor of base 202954d. Read `_validate_labor_token`
   (actions.py:3966) and its call site in `labor_toggle`
   (line 4008, first statement, before the units read and any
   Lua call). Read `UNIT_LABORS` (line 3840) and confirmed the
   fixture (`tests/fixtures/runtime-enums-0.47.05-r8.json`,
   83 names) plus the pinning test
   (`test_unit_labors_matches_runtime_fixture`) exist. Read
   `proof/labor-token-guard/PROOF.md` in full — the prior
   proof's claims match the code at this base.
2. **"No other layer validates the token."** Re-grepped
   `catalog.py`, `routes_actions.py`, `typed_ids.py` for labor
   validation — none. Confirmed both HTTP entry paths
   (`labor` alias, `labor_toggle` registry fallback) funnel
   into `actions.act(..., "labor_toggle", ...)` and hence
   through the guard.
3. **PROOF.md numbers against the evidence.** Every figure
   cross-checked against
   `scratch/labor-token-guard-labor-toggle/verify.jsonl` and
   `verify-summary.json`: 13/13 checks, the exact reason
   strings (including the em-dash rendering), the took_ms
   values (36–95 ms guard refusals; 5918 ms wrong-dwarf;
   7723–8315 ms real toggles), dwarf names/ids (äs
   Oslanlumash 5407, Rakust Cattenaval 5408), baseline labor
   count (19), tick 101323, journal 0 decisions before/after,
   paused True at end. The before-leg error
   `(lua command):426: unknown labor: FARMING` is verbatim
   from the log. Suite result (7514 passed, 2 skipped, 13
   deselected, 1694 subtests) is the literal pytest tail.
   Stack PIDs/ports/display match `stack.json` and the
   teardown output.
4. **The deblibs claim.** The first start attempt did fail
   with `libSDL-1.2.so.0` missing and "scratch RPC never came
   up" (log in `dfhack.log`); the fix (explicit
   `LD_LIBRARY_PATH` from the main repo's deblibs) is in the
   track's scratch script only, and the second attempt came
   up. The PROOF is careful to say the prior track's
   workaround is "not investigated further" rather than
   asserting a cause — honest. The claim that other worktree
   tracks hit the same latent bug follows from
   `reload_fort.HARNESS = Path(__file__).parent.parent`
   (worktree root, no `scratch/deblibs`) — verified by reading
   the code, not by testing other tracks.
5. **Overstatement check.** PROOF §0 says the brief's
   "do not hardcode" is met by fixture-grounding + pinning
   test. That is a judgement call, stated as one, with the
   reasoning (pinned game version → enum cannot drift;
   drift fails loudly). It does not claim a runtime enum
   fetch exists. The "fixture carries 83, not 84" correction
   is the prior track's, credited as such.
6. **Scope / safety.** No live fort touched (scratch stack
   :114/5012/8797 only; live S2/year-run stacks on Mikey's
   asleep machine never contacted). No keystrokes, no dialog
   changes, no deploys, no spending, nothing sent as Mikey.
   No deletions: the scratch DF tree copy and state dir remain
   on disk (teardown stops processes only, by design).
   Neighbouring stacks verified still running after teardown.

## Findings

* None. No code changed, so the usual gates (untrusted-input
  validation, error-kind correctness, duplicated blocks, stale
  comments, new-endpoint tests) have no new surface. The two
  proof files contain no identifiers that need grounding
  beyond the evidence files cited above, and every identifier
  in them (commit hashes, PIDs, ports, dwarf names/ids, file
  paths) was copied from a tool result or a file read in this
  session.
* One nit, already handled in the text: PROOF §2 says the
  prior track "presumably" inherited a usable library path —
  the word "presumably" plus "not investigated further" marks
  it as speculation, which is the correct handling rather
  than a stated fact.

## Verdict

Pre-push review passed. The branch is pushable as a
proof-only record. Recommendation to the coordinator (in
PROOF §5): close the queued brief as already-implemented +
re-verified; do not merge a duplicate guard.

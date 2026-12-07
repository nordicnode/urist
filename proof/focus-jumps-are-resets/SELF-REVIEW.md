# SELF-REVIEW — focus-jumps-are-resets (pre-push gate)

Branch: `track/focus-jumps-are-resets`, base `d5a839b`. Reviewed the full
diff as a critic, not as the author, before committing. This track is
**proof-only: no `src/` or `tests/` changes**, so the gate's code-change
checks (untrusted-input validation, error-path discipline, new public
endpoints with offline tests) have nothing to attach to — recorded
explicitly rather than skipped.

## What the diff contains

- `proof/focus-jumps-are-resets/PROOF.md` — mechanism, numbers, harness
  verdict, teardown verification.
- `proof/focus-jumps-are-resets/evidence.jsonl` — 12 rows: the bracketed
  before/after samples for all 6 craft completions (unit, tick, job,
  all four reset needs). Cross-checked against the PROOF.md table:
  Olon −6,260→396, äs −7,695→396, Cattenaval −8,775→387, Udib #1
  −71,810→396, Udib #2 +380→392, Kib −20,925→397. (The evidence rows'
  "before" tick is the first sample with the job present; the PROOF.md
  depths are the last sample before completion — both are in the raw
  samples, and the decay between them matches the fitted −level/70
  ticks, e.g. Olon −6,150 at tick 1586 → −6,260 at 3175 at level 5.)
- `proof/focus-jumps-are-resets/probe_needs_fjr.lua` — raw game read
  (`soul.personality.needs[].focus_level`, labors, job, jobs list).
- `proof/focus-jumps-are-resets/focus_probe.py` — sample / watch / jumps
  driver.
- `proof/focus-jumps-are-resets/start_scratch.py`,
  `proof/focus-jumps-are-resets/reload_gen2.py` — scratch-stack launchers
  (own tree, :117 / RPC 5017).

Deliberately NOT committed: the raw sample JSONL files (~11 MB) remain
untracked in the worktree. They are the raw evidence; the committed
`evidence.jsonl` is the bracketed record. If the coordinator wants the
raw files before the worktree is deleted, they are at
`proof/focus-jumps-are-resets/samples-*.jsonl` in this worktree.

## Critic findings

1. **Stale docstring (fixed).** `reload_gen2.py` said "334-07-15 save"
   but the code loads 334-07-11 (the 07-15 save was abandoned mid-track
   when it proved blocked on a `topicmeeting` screen). Docstring updated
   to 07-11 with the reason recorded.
2. **Ruff format (fixed).** 3 proof scripts needed reformatting;
   `ruff format` applied, then `ruff check` + `ruff format --check`
   clean on the proof dir.
3. **Pre-existing ruff errors elsewhere (not mine, not touched).**
   `ruff check .` on the whole tree reports 41 errors in OTHER tracks'
   proof dirs (e.g. `proof/appoint-manager-followup/`,
   `proof/appoint-manager-window/`) present on base `d5a839b`. Out of
   scope; not fixed here.
4. **Nits noted, not changed (proof scripts, scratch-only):**
   - `focus_probe.py` `cmd_watch` re-pauses unconditionally in its
     `finally`, even if the game was not paused before the watch. In
     practice the scratch game was always paused first; behaviour is
     visible in its own output ("re-paused (was …)").
   - `start_scratch.py` / `reload_gen2.py` assume `rf.launch_env()`
     returns a dict (no None guard before `env["DISPLAY"] = …`); it
     did on this VM. Log file handles are never closed (one-shot
     scripts). Both hardcode the VM main-repo path — documented as
     scratch-only.
   - `cmd_jumps` treats duplicate-tick rows (re-pause repeats) as
     consecutive samples; deltas there are 0, harmless. The known
     attribution artifact for pre-jobs-list-fix samples
     (vanished-jobs-mine=[]) is documented in PROOF.md §6, with the
     before-sample job field as the reliable attribution.
5. **No secrets.** Grep for password/token/secret/api_key/jwt over the
   proof files: no hits.
6. **No live impact.** All scripts address the scratch stack only
   (:117 / RPC 5017 / the track's own DF tree); DF kills go through
   `reload_fort.kill_df` (PID after cwd check), never bare pkill.
   No keystrokes, no dialog changes, no deploys. The scratch stack
   is down (see PROOF.md §5).
7. **Numbers re-checked.** The PROOF.md craft table, decay fits, and
   hunt counts were re-derived from the sample files with the `jumps`
   subcommand in this session; the gen2b/kib numbers come from the
   live watches run after the VM reboot (Udib −71,810→396,
   Kib −20,925→397).
8. **Harness verdict re-checked.** The audit in PROOF.md §4 was done
   by reading the cited files; no focus delta is added, summed, or
   rendered anywhere in `src/`; the only delta use (diary
   need_met/need_unmet, NEED_BIG_MOVE=25) narrates a reset correctly.
   No code change follows.

## Verification results

- Offline suite (exact AGENTS.md invocation):
  **7484 passed, 2 skipped, 13 deselected, 1680 subtests passed**
  in 344.52 s.
- Ruff on the proof dir: `ruff check` — all checks passed;
  `ruff format --check` — 4 files already formatted.
- Teardown: `teardown_scratch.py check` exit 0, stack DOWN.

Gate: **passed, no blocking issues.** One stale docstring and the
formatting were fixed during the review; the remaining items are
documented nits in scratch-only proof scripts.

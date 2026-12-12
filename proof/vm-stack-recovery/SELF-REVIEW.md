# Self-review — vm-stack-recovery (pre-push gate, offline)

Reviewed the full diff as critic. Findings fixed during review:

1. `python -m dfagent_harness.save_pointer` in
   install-supervisor.sh imported the package `__init__`
   (protobuf chain) — the "stdlib-only" claim was false and a
   broken harness import would block install. Now invoked by
   direct file path. Same class in run_df: save_pointer is
   loaded by file path (cached in `sys.modules` so main()'s
   except and the resolver share one `SavePointerError`
   class — the first cut missed the refusal and tracebacked;
   caught by the exit-2 test).
2. Pruner could delete a deliberate rollback pointer folder
   (not newest, not base). Added `--save-pointer` guard in
   plan + delete-time re-check; malformed pointer refuses the
   prune. Unit + DAEMON.md updated.
3. fort_watch restore refused over a loadable base — exactly
   the pointer-folder-fell shape (base loadable-but-stale).
   `allow_loadable_base` only when the effective pointer save
   differs from the base; stale base preserved aside; default
   refusal unchanged (pinned by test).
4. Daemon pointer write is best-effort-but-journaled; a
   failed write never kills the quicksave, and run_df's
   advance resolution is the backstop.
5. install `--save` write timing: validation up front, write
   after the handover stop-quicksave / before repair starts /
   at install-only exit — a deliberate choice cannot be
   overwritten by the stop-quicksave before df-main reads it.
   Documented that a still-running daemon's later quicksave
   may move an install-only pointer (live fort progressing).
6. recover.sh: proxy credential only in the 0600 temp conf
   (removed after each call), never argv/log; unsafe proxy
   values skipped; invalid timeout env fails the apt step
   non-fatally and recovery proceeds.
7. Journal check: absolute-tick daemon_events rows filtered
   (`tick < 403200`); journal-ahead warns, never refuses
   (unsaved-play gap is normal); backup postdating the
   journal cannot hijack, and with no pointer that shape
   refuses rather than guesses.
8. Requested reloads (eval) bypass pointer resolution and
   never move the pointer; df-main `--request-file` now
   points at the S2 state dir (was run_df's retired-main
   default, contradicting AGENTS.md/fort-watch).
9. Install pre-flight initially refused on a partial save
   dir (other tests create region folders there; neither
   fallback nor pointer existed) — caught by the full suite,
   now skips only that shape; a pointer with a missing save
   still refuses. Pinned by test.
10. Malformed-input coverage: pointer JSON shapes, save-name
   validation table, journal rows, proxy values — all in
   tests/test_save_pointer.py / test_recover_sh.py.

Residual risks / owed live proof: see PROOF.md "Owed".
In particular the daemon-quicksave pointer write and the
supervised 341 load have offline tests only; the coordinator
handover is the live verification. No scratch stack was
started; nothing to tear down.

Suite: full offline invocation
(`DFH_WIKI_DIR=/nonexistent`, exact AGENTS `-k` form):
7845 passed, 2 skipped, 13 deselected, 1770 subtests.
Ruff clean on touched Python; `bash -n` clean on both
scripts.

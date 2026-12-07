# SELF-REVIEW — snapshot-endpoint-live-proof

Pre-push self-review gate (standing rule, Mikey 2026-11-27), done
2026-12-07 by the track agent as critic, not author. Diff: proof
scripts + docs only (`proof/snapshot-endpoint-live-proof/`); **no
`src/` changes, no new endpoints, no daemon changes**.

## What was reviewed

- `bringup.py`, `probe.py`, `probe2.py` (full re-read)
- `PROOF.md` numbers against `results.jsonl` / `summary.json` /
  `results-run-b.jsonl` / `summary-run-b.json` / `daemon-restart-{0..5}.log`
- `git status` / `git diff --stat` for stray files and secrets

## Findings (all fixed before push)

1. **Ruff F401 (2):** unused `import sys` in `probe.py`; unused
   `emit` import in `probe2.py`. Both removed; ruff clean after.
2. **Stale comment:** `probe.py`'s docstring said the first tick
   starts at ~+30 s after daemon start. Measured: the flag lands
   ~+51–66 s (planner thread starts ~+21–36 s, 30 s wait,
   `_pause_guard()` first). Docstring rewritten to state the
   measured timing and point at PROOF.md §4.1.
3. **Token handling checked:** the bearer token is read from
   `<state-dir>/token` and sent only as an `Authorization` header
   to 127.0.0.1:8799. `grep` for the token value across the proof
   dir: no match — no secret in the diff, logs, or results files.
4. **Untrusted input:** the scripts take no user/model/HTTP-body
   input beyond the daemon's own JSON responses, parsed with
   `json.loads` in `try/except` (`fetch()` never raises — every
   outcome, including timeouts and connection errors, is returned
   as data). No parsing of model replies or Lua JSON in this diff.
5. **Error paths:** `restart_daemon` exits non-zero (via
   `SystemExit` with a message) if the port never frees or the
   daemon never becomes healthy — it cannot silently proceed onto
   a dead stack. `run_phase` exits if the cache never warms in
   600 s. The probe's own failure in attempt 1 ("port 8799 never
   freed", caused by the missing `SO_REUSEADDR` + 30 s SIGTERM
   grace) is recorded in PROOF.md §2 with the fix, not hidden.
6. **Duplication:** `probe2.py` reuses `probe.py`'s helpers by
   import; the warm-fetch loop is duplicated once (10-line block)
   because run B's summary shape differs. Acceptable for a
   throwaway proof driver; not worth abstracting.
7. **Numbers re-checked against raw files:** every latency, warm
   time, tick number, and cold-fetch code in PROOF.md §§3–4 was
   re-read from `summary.json`, `summary-run-b.json`, and the
   daemon logs (tick-1 start = `tick 1 done` timestamp minus its
   duration). Warm-time deltas (+7.4 / +11.4 / +35.8 s) recomputed
   from 70.74 s baseline. No number is quoted from memory.
8. **No overclaim:** PROOF.md states the pre-tick window as a
   defect with reproduction rather than merging around it, and
   attributes the run-B warm-time excess to slower daemon startups
   (health +27.2/+36.1 s vs +20.7 s baseline) with the reasoning
   that a 503 holding no lock cannot delay the tick — the
   attribution is labelled as reasoning, not measurement.
9. **Scratch hygiene:** the stack is down (teardown check rc=0;
   see PROOF.md §6). The scratch DF copy, save, and state dir
   remain under `~/workspace/df-agent-harness/scratch/` (not
   committed — gitignored); only `proof/` is in this diff.

## Offline suite

Ran the exact AGENTS.md offline invocation in the worktree (no
src changes, so this is a sanity check on the base, not on the
proof): **7437 passed, 2 skipped, 13 deselected, 1652 subtests
passed, rc=0** in 311.7 s. Log: `offline-tests.log`.

## Gate verdict

**Pass, no issues remaining.** The two ruff findings and the stale
comment are fixed in the pushed diff. Proof-only change; nothing
in the diff touches game, daemon, or live state.

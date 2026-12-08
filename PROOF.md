# PROOF — scratch-teardown-reliability

Branch: `track/scratch-teardown-reliability`, base `origin/main`
(c29a7d8). Worktree:
`/home/mikey/urist-worktrees/scratch-teardown-reliability`.
Do NOT merge — coordinator gates and merges.

## What was built

- `scripts/teardown_scratch.py` — the shared teardown helper
  (stdlib-only). Three subcommands:
  - `record` — writes the stack file (JSON: track, df_dir,
    state_dir, display, http_port, df_port, pids). Refuses live
    markers (:99, ports 5000/8766, the main DF tree, the live
    state dir) at record time.
  - `teardown` — verifies every recorded PID (cwd / cmdline /
    display / ports / cgroup), refuses the WHOLE run and kills
    nothing when any PID is live, supervised, or not this
    stack's process; then stops daemon (SIGTERM, grace, then
    SIGKILL), DF (SIGKILL — it ignores SIGTERM), Xvfb (SIGTERM,
    then SIGKILL), re-verifying identity immediately before
    each signal; then verifies all PIDs gone and the ports /
    display socket free. Never bare `pkill -x Dwarf_Fortress`
    / `pkill -x Xvfb`. Stops processes only — deletes nothing.
  - `check` — the coordinator gate: kills nothing, exit 0 only
    when the whole stack is down (PIDs gone AND ports free AND
    X11 socket gone), 1 still up, 2 bad stack file, 3 refused.
  - Exit codes: 0 ok, 1 incomplete / still up, 2 bad input /
    malformed stack, 3 refused.
- `tests/test_teardown_scratch.py` — 29 tests (27 subtests):
  malformed-stack table, per-PID verification against a fake
  /proc tree (live cwd / live display / live ports / wrong
  cwd / wrong state dir / supervised / zombie / stale),
  port-free check, stack round-trip, and an end-to-end
  teardown of fake processes (python binaries copied under
  the DF / Xvfb names so comm matches, temp dfh.py daemon)
  plus a refusal run that proves nothing is killed.
- `AGENTS.md` — teardown as definition-of-done (new "Scratch
  stacks — record the stack, tear it down" section under How
  to run things) and the merge gate (`check` command, exit-code
  meaning) in Push rules.

## Live proof: helper on a scratch stack I started myself

Stack (all free at start, verified by inventory): Xvfb :112,
DF RPC 5013, daemon HTTP 8798, DF dir
`<worktree>/scratch/teardown-proof/df` (copy of m2-embark/df
with only the region5 save), daemon state dir
`~/.config/df-agent-harness-scratch-teardown`. DF loaded
region5 and was left PAUSED; daemon started with loop_paused
so it never decided anything.

- Started 2026-12-06 ~12:45 PT: Xvfb pid 3025830, DF pid
  3025861 (region5 loaded, focus dwarfmode/Default, date
  243-12-18, paused=True, citizens=6, drink=18), daemon pid
  3026966 (`dfh: healthy`, HTTP 8798). Stack file recorded at
  `scratch/teardown-proof/stack.json` (gitignored scratch/).
- `check` before teardown: exit 1 — daemon/df/xvfb all "ok"
  (verified identities printed), http 8798 + RPC 5013 still
  listening, X11 socket :112 still present.
- `teardown`: exit 0 in 13.78 s — daemon SIGTERM exited
  gracefully, DF SIGKILLed, Xvfb SIGTERM exited, "stack
  'scratch-teardown-reliability' is DOWN (all pids gone, ports
  free)".
- `check` after teardown: exit 0 — all three PIDs down.
  Ports 5013/8798 free, X112 socket gone (verified by
  inventory + `ss`).

## Refusal proofs (all live-resolved, nothing killed)

Ran `/home/mikey/teardown-refusal-proof.py` 2026-12-06 ~12:52 PT
(all OK):

- Live DF as the stack's DF (pid 2994885, resolved live):
  teardown exit 3, refused, live DF untouched. Note: the
  refusal fired on the supervised-cgroup check (the live DF
  runs under a urist-*.service unit); the cwd/port live
  refusals are proven by the offline fake-/proc tests.
- Live daemon as the stack's daemon (pid 3024653, resolved
  live — it had restarted since the brief's 2943352 and since
  my own 12:30 PT sighting of 2998898, which is why PIDs are
  never hardcoded): teardown exit 3, refused, untouched.
- Another track's DF as the stack's DF (year-run-save-strategy
  DF 2971394, resolved live): teardown exit 3, refused on cwd
  mismatch, untouched (verified alive afterwards).
- Fully stale stack file (pids 999991/999992/999993): teardown
  exit 0 — stale PIDs are "already gone", not an error. (The
  brief says "refuses an unknown/stale PID": a *running* PID
  that is not the stack's is refused; a *dead* PID is already
  down. Treating a stale pidfile as a refusal would block
  teardown after a crash, which is when it is needed most.)
- `check` on the real (now dead) stack file: exit 0.

## Suite + ruff

Exact AGENTS.md offline invocation, 2026-12-06 ~12:36 PT:
`.venv/bin/python -m pytest tests/ -q
--ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
TestCatalogLive and not TestDiagnoseLive and not TestSitesLive
and not TestTasksLive and not TestWikiLive"`:
**7152 passed, 2 skipped, 13 deselected, 1559 subtests passed
in 256.12s.** `ruff check src scripts tests`: **All checks
passed!** New tests alone: 29 passed, 27 subtests, 0.97s.
Note: the worktree has no real `.venv` (none of the track
worktrees do); `.venv` here is a symlink to
`/home/mikey/urist/.venv`, which is how the running tracks
invoke the daemon too. The symlink is NOT committed (see
SELF-REVIEW.md — `.gitignore`'s `.venv/` pattern does not
cover a symlink).

## Deviation from the brief (flagged, not hidden)

The brief says the daemon "needs ~30 s to exit; wait 40 s
before SIGKILL". The repo's own evidence says otherwise:
`dfh.py` `STOP_WAIT_TIMEOUT_S` is 180 s and the daemon unit's
TimeoutStopSec is 180 s, with observed graceful stops of
53–130 s (forced quicksave + lock drain). A 40 s grace would
SIGKILL a healthy daemon mid-quicksave. The helper defaults
to 180 s (`--daemon-grace-seconds` overrides it). The proof
run's daemon exited gracefully in ~13 s (freshly loaded,
paused fort), so the 180 s is a ceiling, not a cost.
Coordinator: lower the default only if you disagree with the
180 s evidence.

## Final inventory (2026-12-06 ~12:55 PT, after teardown)

Live stack intact, never touched: Xvfb :99 pid 15920, live DF
2994885 (cwd `third_party/df_47_05`, :99, RPC 5000), live
daemon 3024653 (HTTP 8766, state
`df-agent-harness-scratch-s2`). Running tracks' stacks left
alone — daemons/Xvfbs all present with unchanged PIDs:
hal-diary-writer daemon 2967153 (:110, 8796), Xvfb 2964640;
year-run-save-strategy daemon 2971764 (:111, 8797), Xvfb
2971371, DF 2971394; live-df-crash-cluster daemon 2980160
(:107, 8795), Xvfb 2978718. My proof PIDs (3025830 / 3025861 /
3026966) are all gone; ports 5013/8798 free; X112 socket gone.

Three DF identity changes happened during my run that were
NOT mine — my only kills were the three proof PIDs, and every
refusal run verified its target alive afterwards:
- hal-diary-writer DF 2964653 (5010) is GONE with no
  replacement yet (it was up at 12:0x PT). I never signalled
  it. Flagging to the coordinator: that track may be stuck
  without a DF, or it restarted it itself after my inventory.
- live-df-crash-cluster DF restarted 2978750 → 3027207 (same
  cwd, :107, RPC 5012) — that track is about crashes, so a
  restart is its own business.
- m2-embark DF restarted 3003007 → 3025658 (:98, RPC 5001).

Left on disk by design (teardown deletes nothing): the proof
DF copy at `scratch/teardown-proof/df`, the proof daemon state
dir `~/.config/df-agent-harness-scratch-teardown`, the stack
file, and my one-shot scripts `/home/mikey/teardown-*.py`
(inventory / launcher / refusal proof — re-runnable).

## Honest gaps

- Enforcement is unproven until the next track actually uses
  it: the mechanism exists and is proven on my own stack, but
  no track has yet recorded a stack file and torn down with
  it. The gate check only works when the track's PROOF.md
  names its stack.json path.
- `record` is a manual step at startup: a track that forgets
  to record has nothing to tear down with. There is no
  auto-discovery of "which stack belongs to track X" — that
  would need a registry, which this track deliberately did
  not build (it would have to guess ownership, which is
  exactly the failure mode).
- A stale X11 socket (Xvfb killed -9 or crashed without
  removing it, e.g. the leftover `/tmp/.X11-unix/X103` from
  the designate-dig orphan) makes `check` report the stack
  still up even when every PID is gone. The helper does not
  remove sockets itself (removing another process's socket
  would be guessing). A stale socket needs one manual `rm`.
- The helper verifies the three recorded PIDs only: a track
  that starts extra processes outside the stack file (a
  second daemon, a stray `dfh.py start` launcher) is not
  covered. The stack file is the contract; anything outside
  it is invisible.

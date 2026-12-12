# g2-ghost-seed (G2) — proof

Track `track/g2-ghost-seed`, worktree
`~/workspace/df-agent-harness-worktrees/g2-ghost-seed`.
VM only. Prep (offline audit + non-dict-`data` fix) landed on
main; the fresh-state-dir live proof was run 2026-12-12 on main
`37abcae` following the sequence below exactly — **PASS**, both
halves (fresh start silent; seeded restart seeds). Evidence in
"Live proof — run 2026-12-12" below. Scratch stack torn down
and verified (teardown rc 0, check rc 0). G2 is closable on
this evidence; the gap-register flip is the coordinator's.

## The gap (G2)

Gap register G2: on a fresh state dir the ghost seed
(`Daemon._seed_ghost_names`, LP-13) opened `events.jsonl`
unconditionally; the file does not exist until the bus first
publishes, so every first daemon start logged
`daemon_error 'ghost seed failed: [Errno 2] … events.jsonl'`
(found live 2026-12-02 on S1). Fix merged in `269318b`
(`8785d96`): `FileNotFoundError` returns silently ("no ghosts
yet"); other failures still log `daemon_error`;
`TestGhostSeedFreshDir` (3 tests). Merge + register both state
the fresh-state-dir live proof is still owed: *a daemon start on
a fresh state dir logs zero `daemon_error` rows for the ghost
seed.* The one attempt (dead DF port 5999) was inconclusive by
construction — `client.connect()` precedes `_seed_ghost_names()`
in start, so start failed before the seed ran. **The live proof
therefore requires a real scratch DF answering RPC**; a dead-port
start proves nothing.

## Audit of the current path (main f8120b9)

Start order (`Daemon.start` → `_start_after_http_bind`,
daemon.py): `_log_d_init_settings` → `EventBus(journal_path=
state_dir/events.jsonl)` → HTTP bind → `client.connect()` →
watcher install → VG-36c baseline → itemdef repair → drainer
(`drain_start_offset`: fresh dir drains from the watch log's
current end, no history replay) → `watcher_continuity` row →
rewind check → diary recovery → season seed →
`known_arrival_ids_from_journal(events.jsonl)` →
`arrivals_seeded` row → death backfill → `deaths_backfilled`
row → **`_seed_ghost_names()`** → accounting seed → poller
start → bus publish `daemon_started` → `daemon_started` +
`job_suppressed_reset` rows → planner/tick-watch threads →
phase `ready`.

Facts the live sequence relies on, verified in code:

- `EventBus.__init__` does **not** create `events.jsonl`
  (`_load_journal` returns if absent); only `publish` creates
  it (append mode). The first publish in a normal start is
  `daemon_started`, after the seed — so on a fresh state dir
  the seed genuinely runs against a missing file. (The poller
  starts just before that publish and could in principle
  publish a drained event first; that is still after the seed,
  so it does not weaken the proof — but do not assert
  `daemon_started` is `seq` 1.)
- The other fresh-dir journal readers before the seed already
  handle a missing file silently: `known_arrival_ids_from_journal`
  returns an empty set on `OSError`; the death backfill reads
  zero deaths. Neither logs a `daemon_error` for the missing
  file, so a fresh start's journal is clean apart from any
  unrelated failure (watcher install, accounting) — which is
  why the bar is worded "zero `daemon_error` rows **for the
  ghost seed**", and the sequence asserts on the detail text,
  not on the kind count alone.
- `scripts/scratch_daemon.py init` writes **only** `config.json`
  into the state dir (`loop_paused: true`, `diary_enabled:
  false`). It does not create `events.jsonl` or `journal.db` —
  so init-then-start on a brand-new state dir is a true
  fresh-dir start, and `loop_paused` means the planner decides
  nothing while the proof is read.

### New finding from the audit (fixed here)

The per-line skip covered bad JSON and non-dict lines, but not
a report line whose `data` is not a dict:
`(_ev.get("data") or {}).get("text")` raises `AttributeError`
for `data` = string/list/number/bool. That aborted the whole
seed via the outer handler: one `daemon_error 'ghost seed
failed: …'`, every later ghost in the journal lost, and the
`ghosts_seeded` row suppressed even for names already read.
Probed offline against f8120b9 before fixing (12 shapes:
empty/blank/non-dict lines/non-string text/truncated last
line/bad UTF-8/CRLF/no trailing newline all behaved; the four
non-dict-`data` shapes failed). Fix: skip the line when `data`
is not a dict — the same guard `known_arrival_ids_from_journal`
already uses. No behaviour change for well-formed journals,
missing files, or unreadable files (directory in place of
`events.jsonl` still logs one `ghost seed failed`).

## What changed

- `src/dfagent_harness/daemon.py` — `_seed_ghost_names`: non-dict
  `data` lines are skipped per line (comment cites the audit).
- `tests/test_daemon.py` — `TestGhostSeedFreshDir` grows 3 → 7
  tests (21 subtests):
  - empty / blank-only journal seeds nothing, no error, no
    `ghosts_seeded` row;
  - dangling-symlink `events.jsonl` (open raises
    `FileNotFoundError`) stays silent;
  - malformed-line table (17 shapes: non-JSON, truncated,
    non-dict JSON values, `data` string/list/int/bool/null/
    missing, non-string `type`, non-string `text`, invalid
    UTF-8 bytes) — each followed by a live-grounded ghost
    report (Lòr Mebzuthkin, 2026-11-29 journal) which must
    still seed, with zero `daemon_error`;
  - malformed line after the ghost (plus a duplicate
    announcement) keeps the name and the single
    `ghosts_seeded` row.
  - Bug-catch: the new tests fail on f8120b9 exactly on the
    four non-dict-`data` shapes (5 failures incl. the
    after-ghost ordering test) and pass with the fix.

## Offline proof

- Focused: `.venv/bin/python -m pytest
  tests/test_daemon.py::TestGhostSeedFreshDir -q` — **7 passed,
  21 subtests passed**.
- Full offline suite (exact AGENTS.md invocation) in this
  worktree: **8144 passed, 8 failed, 2 skipped, 13 deselected,
  1908 subtests passed** (353 s). All 8 failures are
  `test_install_supervisor.py::TestInstallSupervisorStep2`
  (exit 7 from the install pre-flight): a worktree-environment
  artifact — the real `~/.config/df-agent-harness-scratch-s2/
  live-save.json` pointer exists, but the worktree has no
  `third_party/df_47_05` save tree for it to resolve against,
  so the pre-flight refuses. The same file passes **10/10 in
  the main checkout at f8120b9**, and the 8 fail standalone in
  this worktree independent of this diff (which touches only
  `daemon.py` ghost seed + its tests). Coordinator's
  merged-tree suite is the authoritative run.
- Ruff: `ruff check src/dfagent_harness/daemon.py
  tests/test_daemon.py` — clean.

## Live proof — exact sequence (as run 2026-12-12)

Preconditions: VM only; a scratch DF that is **free** (no other
daemon attached — do not share the trade scratch fort; a second
daemon on one DF fights the first). Defaults below are the
standard scratch stack (Xvfb `:98`, DFHack RPC 5001 — the
`scratch/m2-embark/df` tree's `remote-server.json` already
carries port 5001 — daemon HTTP 8770); if any of those is busy,
pick a free display/ports and substitute consistently
(`--display/--df-port/--http-port` on both scripts; a different
RPC port also needs that port in the scratch tree's
`dfhack-config/remote-server.json`, both keys kept). Run from
the main checkout (the scratch DF tree lives there, gitignored;
a worktree has no `scratch/m2-embark/df`). Never the live
markers `:99` / 5000 / 8766 / live state dir — `scratch_daemon`
and `teardown_scratch record` refuse them.

```sh
cd ~/workspace/df-agent-harness
STATE=~/.config/df-agent-harness-scratch-g2-$(date +%Y%m%d%H%M%S)
DFDIR=$PWD/scratch/m2-embark/df

# 1. Scratch DF up, fort loaded and paused. (Skip the reload if
#    the scratch DF is already running this fort paused with no
#    daemon attached; reload_fort kills/relaunches the DF in
#    $DFDIR by PID after cwd check — only when that tree is free.)
Xvfb :98 -screen 0 1024x768x24 >/tmp/xvfb98-g2.log 2>&1 &
.venv/bin/python scripts/reload_fort.py region5 --exact \
    --df-dir "$DFDIR" --df-port 5001 --display :98
(cd "$DFDIR" && ./dfhack-run lua \
  'print("PROBE-OK df="..dfhack.getDFVersion().." dfhack="..dfhack.getDFHackVersion())')
#    expect: PROBE-OK df=v0.47.05 linux64 dfhack=0.47.05-r8
#    and the fort loaded paused (reload_fort verifies).

# 2. Brand-new state dir. init writes config.json ONLY
#    (loop_paused=true, diary off).
.venv/bin/python scripts/scratch_daemon.py \
    --state-dir "$STATE" --df-dir "$DFDIR" \
    --http-port 8770 --df-port 5001 --display :98 init

# 3. BEFORE snapshot — the fresh-dir precondition. Both must be
#    absent; if either exists the run proves nothing, stop and
#    pick a new $STATE.
ls -la "$STATE"                 # expect: config.json only
test ! -e "$STATE/events.jsonl" && test ! -e "$STATE/journal.db" \
    && echo FRESH-DIR-OK

# 4. Start the daemon against the scratch fort. (DFH_AGENT_TOKEN
#    must be unset; scratch_daemon refuses otherwise.)
env -u DFH_AGENT_TOKEN .venv/bin/python scripts/scratch_daemon.py \
    --state-dir "$STATE" --df-dir "$DFDIR" \
    --http-port 8770 --df-port 5001 --display :98 start

# 5. Wait for ready (health needs no auth; startup on a scratch
#    fort is well under the mature-fort 80-150 s).
until curl -s http://127.0.0.1:8770/v1/health | grep -q '"ready": true'; do sleep 2; done
curl -s http://127.0.0.1:8770/v1/health   # phase "ready", error null

# 6. Record the stack for teardown (PIDs: daemon from
#    $STATE/daemon.pid; DF/Xvfb from ps, cwd/cmdline checked).
.venv/bin/python scripts/teardown_scratch.py record \
    --track g2-ghost-seed --df-dir "$DFDIR" --state-dir "$STATE" \
    --display :98 --http-port 8770 --df-port 5001 \
    --daemon-pid "$(cat "$STATE/daemon.pid")" \
    --df-pid <df-pid> --xvfb-pid <xvfb-pid> \
    --out "$STATE/stack.json"
```

### Expected journal rows (read BEFORE stopping)

```sh
sqlite3 "file:$STATE/journal.db?mode=ro" \
  "SELECT id, kind, detail FROM daemon_events ORDER BY id;"
ls -la "$STATE"   # events.jsonl + journal.db now exist
grep -c daemon_started "$STATE/events.jsonl"   # >= 1
```

Core rows, in order (ids consecutive from 1; `may` rows depend
on fort state and do not affect the bar):

| # | kind | detail (expected) |
|---|------|-------------------|
| 1 | `d_init_settings` | AUTOSAVE/AUTOBACKUP summary from the scratch tree's `d_init.txt` |
| may | `autosave_request_initial`, `save_dir_baseline` | VG-36c baseline values for region5 |
| — | `watcher_continuity` | `restored=False offset=<watch-log size> last_tick=… seen=0` (fresh dir: drain starts at log end) |
| — | `arrivals_seeded` | `0 known arrival ids from journal` |
| — | `deaths_backfilled` | `0 deaths backfilled from journal` |
| — | *(ghost seed)* | **NO ROW — this silence is the proof** |
| — | `accounting_unseeded` (or `accounting_seeded`) | fresh-dir accounting seed note |
| — | `daemon_started` | `pid <daemon pid>` |
| — | `job_suppressed_reset` | per-run suppression registry note |

Pass criteria (all must hold):

1. **Zero rows with `kind='daemon_error'` and detail like
   `ghost seed failed%`** — the G2 bar. (Any other
   `daemon_error` is a separate finding; name it, don't
   silently pass or fail G2 on it.)
2. **Zero `ghosts_seeded` rows** (fresh journal, no ghosts).
3. `arrivals_seeded` = 0 and `deaths_backfilled` = 0 (proves
   the seed really ran against the fresh dir, not a reused
   one), `daemon_started` present, health `ready`.
4. `events.jsonl` exists after start and contains
   `daemon_started` (the bus created it by publishing, after
   the seed ran against its absence).
5. No decision rows (`SELECT count(*) FROM decisions;` = 0 —
   `loop_paused` held; the proof decided nothing).

Optional second half (same stack, 2 minutes, proves the seed
still works when there IS a journal): stop the daemon, append
one live-grounded ghost report line to `$STATE/events.jsonl`
(`{"type":"report","data":{"text":"Lòr Mebzuthkin, Ghostly
Carpenter has risen and is haunting the fortress!"}}`), start
again on the same state dir, and expect exactly one
`ghosts_seeded` row (`1 ghost name(s) from journal: Lòr
Mebzuthkin`) and still zero `ghost seed failed` rows. Note the
restart's `arrivals_seeded`/`deaths_backfilled` may now be
non-zero if the poller journaled anything — that does not
affect the ghost assertions.

### Teardown

```sh
.venv/bin/python scripts/scratch_daemon.py \
    --state-dir "$STATE" stop   # graceful; stop-time quicksave
                                # saves the scratch fort — expected
.venv/bin/python scripts/teardown_scratch.py teardown \
    --stack "$STATE/stack.json"
.venv/bin/python scripts/teardown_scratch.py check \
    --stack "$STATE/stack.json"   # exit 0 = stack down
```

Record in the closing proof: the BEFORE listing (config.json
only), the full `daemon_events` dump, health output, teardown
verification (PIDs gone, ports/display free), then flip G2 in
the gap register citing the journal dump. Keep `$STATE` (do
not delete) until the flip is gated.

## Live proof — run 2026-12-12 (main 37abcae)

Scratch stack: Xvfb `:98` pid 40287, scratch DF pid 40381
(`scratch/m2-embark/df`, RPC 5001), daemon HTTP 8770. Main
stack untouched (stopped; :99/5000/8766 never used).
`reload_fort.py region5 --exact`: loaded `date=245-06-25
paused=True citizens=1`, GUARD 1/2 OK.
`PROBE-OK df=v0.47.05 linux64 dfhack=0.47.05-r8`.

State dir (brand-new, kept for the gate):
`~/.config/df-agent-harness-scratch-g2-20261212065640`.
BEFORE: `config.json` only (187 bytes, `loop_paused: true`,
`diary_enabled: false`); `events.jsonl` and `journal.db`
absent — `FRESH-DIR-OK`.

Daemon pid 40699, health `ready: true`, `startup_phase:
"ready"`, `startup_error: null`, `startup_elapsed_s: 19.0`,
`df_reachable: true`. Stack recorded to `$STATE/stack.json`
via `teardown_scratch.py record` (rc 0).

`daemon_events` rows 1–9, exactly as expected (row 3 detail
abbreviated; full dump in `$STATE/journal.db`):

```
1|d_init_settings|AUTOSAVE=NONE AUTOBACKUP=YES (…/d_init.txt)
2|autosave_request_initial|autosave_request initial value: false
3|save_dir_baseline|save dir baseline: world.sav mtime …; backups: region5, …
4|watcher_continuity|restored=False offset=0 last_tick=None seen=0
5|arrivals_seeded|0 known arrival ids from journal
6|deaths_backfilled|0 deaths backfilled from journal
7|accounting_seeded|0 live job ids, 0 completed pairs from journal; fort region5
8|daemon_started|pid 40699
9|job_suppressed_reset|suppression registry reset on daemon start …
```

No ghost-seed row between 6 and 7 — the silence is the proof.
Rows 10–102 are baseline `new_arrival` rows, 103
`areas_warmed|29 areas cached at start`; no other kinds.

Assertions (read before stopping):

```
ghost-seed-failed|0     (kind='daemon_error' AND detail LIKE 'ghost seed failed%')
daemon_error-total|0
ghosts_seeded|0
decisions|0
grep -c daemon_started events.jsonl  →  1
events.jsonl seq 1 = {"type": "daemon_started", … "pid": 40699}
```

All five pass criteria hold.

Optional second half (seeded restart), also run: graceful
stop (pid 40699, rows 104–108; quicksave skipped, dated
backup `region5-00245-06-25` already exists), appended the
live-grounded ghost report line for Lòr Mebzuthkin to
`events.jsonl`, restarted on the same state dir (pid 41054,
health ready, `startup_elapsed_s: 11.8`):

```
113|arrivals_seeded|93 known arrival ids from journal
114|deaths_backfilled|0 deaths backfilled from journal
115|ghosts_seeded|1 ghost name(s) from journal: Lòr Mebzuthkin
116|accounting_seeded|37 live job ids, 0 completed pairs from journal; fort region5
117|daemon_started|pid 41054
ghost-seed-failed|0   daemon_error-total|0   ghosts_seeded|1   decisions|0
```

Exactly one `ghosts_seeded` row, still zero ghost-seed
failures — the seed works when there IS a journal.

Teardown: stack re-recorded with daemon pid 41054, graceful
`scratch_daemon stop` (rc 0), then
`teardown_scratch.py teardown --stack $STATE/stack.json`
**rc 0** (daemon already gone, DF 40381 SIGKILLed after
cwd/display verification, Xvfb 40287 SIGTERM exited, "stack
'g2-ghost-seed' is DOWN (all pids gone, ports free)") and
`teardown_scratch.py check` **rc 0**. Ports 5001/8770 free,
`/tmp/.X98-lock` gone, no pids remain. `$STATE` kept (not
deleted) until the G2 flip is gated.

## HANDOVER

- G2 live proof PASS on main `37abcae`, both halves; evidence
  above, journal at
  `~/.config/df-agent-harness-scratch-g2-20261212065640/journal.db`
  (kept). Coordinator: flip G2 in the gap register citing
  rows 1–9 (ghost silence) + row 115 (seeded restart).
- This commit is proof-only (PROOF.md); the code fix and tests
  are already on main (prep commit merged; rebase onto
  `37abcae` dropped it as patch-identical).
- Scratch stack DOWN, verified rc 0 / check rc 0; merge gate
  `teardown_scratch.py check --stack
  ~/.config/df-agent-harness-scratch-g2-20261212065640/stack.json`.
- Main stack was not started; region5 scratch fort left
  paused on shutdown, save untouched except the pre-existing
  dated backup noted in row 106.

## Self-review

Pre-push self-review gate (critic read of the diff): the change
is one `isinstance` guard mirroring the existing
`known_arrival_ids_from_journal` pattern; untrusted-input shapes
are covered by the 17-shape table plus empty/blank/symlink/
directory cases; error paths unchanged (missing = silent,
unreadable = one `daemon_error`, corrupt line = skipped); no
new endpoint, no duplicated block, docstring already states
the per-line-skip contract the fix now honours. (Prep-time
note; the live claim now rests on the 2026-12-12 run above,
not on the offline tests.)

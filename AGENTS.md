# AGENTS.md — operating instructions for an AI working on this repo

This file is for an AI agent working ON Urist, not for a user running it.
(For the user-facing guide, read README.md. For the full setup, read
docs/SETUP.md.)

## What this is

Urist is a harness that lets any AI play Dwarf Fortress fortress mode
autonomously. It sits between the game and the AI: it reads the full state
of the fort, turns it into a form an AI can understand, lets the AI act
through a clean API, and pings the AI the moment something happens.

It is pinned to **Dwarf Fortress 0.47.05** with **DFHack 0.47.05-r8**. That
version is a deliberate choice, not a limitation. **Never propose or start
a 50.x port.**

## Project layout

```
src/dfagent_harness/   the harness: observe, actions, events, planner,
                       daemon, server, assembler, store, diary, dwarves,
                       dialogs, materials, placement, sites, wiki
src/dfhack_rpc/        minimal DFHack RPC client (stdlib + protobuf)
src/dfagent_harness/lua/  Lua helpers run inside the game via DFHack
scripts/               CLIs: dfh (daemon), dfh-observe, dfh-act,
                       dfh-events, m1_driver, reload_fort, recover.sh,
                       rebuild_diary, retry_diary, rpc_smoke,
                       freepi_token_poll, install-supervisor.sh
scripts/supervisor/    run_df.py — systemd wrapper: reload + watch one DF
systemd/               urist-*.service + urist-stack.target (boot supervisor)
docs/                  OBSERVE.md, ACTIONS.md, EVENTS.md, DAEMON.md,
                       PLANNER.md, PROTOCOL.md, ACCEPTANCE.md,
                       DIALOGS.md, ADVANCED_MECHANICS.md, SETUP.md
assets/                logo.png + headings/*.png (Kruggsmash tileset
                       glyphs), kruggsmash-tileset.png (source),
                       build-logo.py + build-readme-images.py
                       (generators — run with system python3)
tests/                 unit tests plus live tests against a running fort
third_party/df_47_05/  DF + DFHack install (gitignored)
third_party/downloads/ original tarballs (kept, never re-download)
saves-clean/           pristine clean-base save (gitignored, local only)
logs/                  M1 run logs (m1-*.jsonl)
```

The coordinator log (what was done, when, and why) lives outside the repo:
`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/coordinator-log.md`.
Log everything there. GOAL.md in the same goal dir is the design record.

## How to run things

- **Python:** always `.venv/bin/python`. Never the system python3 — it has
  no pytest and no protobuf.
- **Tests:** `.venv/bin/python -m pytest tests/ -q`. The offline tests pass
  without a game. The live tests need the game and the daemon running,
  and fail without them — that is expected, not a regression. The full
  suite takes ~6 minutes. **Offline invocation (do not improvise it):**
  ignore every `*_live.py` file AND deselect the six live classes that
  live in non-live files, by exact class name:
  `.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"`.
  Do NOT use `-k "not live"` or `-k "not Live"`: `-k` matching is
  case-insensitive, so "live" also deselects the scoring tests whose
  names contain "lives" (silently dropping 3 tests). A partial ignore
  once ran live tests against the game and advanced it to tick 135706.
- **The game:** launch with `./dfhack`, NEVER `./df` (`./df` runs vanilla
  DF with no DFHack loaded). It runs under Xvfb on display `:99`
  (`Xvfb :99 -screen 0 1024x768x24`). DFHack RPC listens on **TCP 5000**.
  Verify with `./dfhack-run lua 'print("PROBE-OK df="..dfhack.getDFVersion().." dfhack="..dfhack.getDFHackVersion())'`
  — it must print `PROBE-OK df=v0.47.05 linux64 dfhack=0.47.05-r8`.
  **DF ignores SIGTERM.** Stop it by PID after confirming its cwd
  via `/proc/<pid>/cwd` (main = `third_party/df_47_05`, scratch =
  `scratch/m2-embark/df`). **Never use bare `pkill -9 -x
  Dwarf_Fortress`** — it matches by process name and kills every DF
  at once (it killed the main fort while targeting the scratch DF on
  2026-11-27). `reload_fort.py` kills by PID after confirming the
  cwd and sets the deblibs LD_LIBRARY_PATH itself (fixed 2026-11-27,
  cb47dcc).
- **The daemon:** `.venv/bin/python scripts/dfh.py start|stop|status`.
  HTTP API on `127.0.0.1:8765` by default (the live S2 daemon is on
  8766, state dir `~/.config/df-agent-harness-scratch-s2`), bearer
  token in `~/.config/df-agent-harness/token` (0600) — the S2 token
  lives in the S2 state dir. `/v1/health` needs no auth.
  The daemon keeps dying when the exec service restarts; restart it with
  `dfh.py start`. After a restart the `/v1/status` cache is stale —
  trust the live snapshot (`GET /v1/snapshot`), not `/v1/status`.
  `dfh.py stop` can claim "no daemon running" when the pid file is stale;
  SIGTERM the pid directly.
- **The supervisor (boot auto-recovery, 2026-11-27; repointed to S2
  2026-12-03):** the stack is supervised by systemd so a reboot
  brings it back with no human in the loop. Units live in the repo
  (`systemd/urist-*.service`, `urist-stack.target`); install with
  `bash scripts/install-supervisor.sh` (copies units to
  /etc/systemd/system, enables the target, stops the manual stack,
  starts the target). Status: `systemctl status urist-stack.target`,
  `systemctl is-active urist-df-main.service urist-daemon.service`.
  `systemctl stop/start urist-stack.target` stops/starts the whole
  stack in dependency order (daemon first on stop, so its stop-time
  quicksave lands while DF is still up). The stack is the live S2
  fort only — four units (xvfb-main, df-main, daemon, fort-watch).
  Main DF loads the **live-save pointer**
  (`~/.config/df-agent-harness-scratch-s2/live-save.json`,
  2026-12-11): the unit's reload command carries `{save}` and
  run_df resolves it via `src/dfagent_harness/save_pointer.py`
  — pointer written by the daemon's verified quicksave,
  fort_watch restores, and `install-supervisor.sh --save
  <folder>` (`--allow-older-save` for a deliberate rollback).
  The old unit pin (`gen2-region7-00332-01-15 --exact`) went
  stale when the fort was played from the dated backup
  `gen2-region7-00332-0-00341-04-05` — installing as-is would
  have rolled back ~9 years. The lineage anchor is DERIVED
  from the pointer save (2026-12-14,
  `save_pointer.derive_lineage_anchor`): the hardcoded
  `--fallback-save`/`--save` anchor then named the retired
  region7 base while the live lineage was `gen2-region6-*`,
  so a crash restore would have found no backup. No unit,
  install script, or pruner default may pin a save/anchor.
  A lagging pointer advances to the newest intact dated
  backup of its own lineage the journal proves the fort
  reached; a missing pointer or missing/torn pointer save
  REFUSES (exit 2) — never a silent fallback to a stale
  base; bootstrap is `install-supervisor.sh --save`.
  `install-supervisor.sh` pre-flights the same resolve and
  refuses (exit 7) before installing a supervisor that
  would roll back or guess a lineage. The daemon runs on
  8766 with RPC 5000 and state dir
  `~/.config/df-agent-harness-scratch-s2`; the watcher
  derives its anchor from that state dir's pointer every
  poll (crash-checking the pointer folder, restoring into
  the derived base). The scratch units (df-scratch, daemon-scratch,
  xvfb-scratch) are NOT in the target — scratch work is manual.
- **Scratch stacks — record the stack, tear it down (2026-12-06).**
  A scratch stack is a scratch DF + scratch daemon + Xvfb on
  their own display and ports (the m2-embark default is :98 /
  RPC 5001 / HTTP 8770; other tracks use :107/:110/:111 with RPC
  5010+ and HTTP 8795+ — always pick a free display and free
  ports, and record what you picked). Tracks kept leaving
  scratch stacks running after merging (a designate-dig DF sat
  4 hours after its track finished; the coordinator tore down
  3 scratch DFs, a scratch daemon, and 4 orphaned Xvfbs by hand
  on 2026-12-06). The rule now:
  1. At startup, record the stack:
     `.venv/bin/python scripts/teardown_scratch.py record --track
     <track> --df-dir <scratch df dir> --state-dir <scratch
     daemon state dir> --display :<n> --http-port <n> --df-port
     <n> --daemon-pid <pid> --df-pid <pid> --xvfb-pid <pid>
     --out <scratch dir>/stack.json`. Keep the file with the
     track's scratch state (under /home/mikey, never /tmp). The
     record refuses live markers (:99, ports 5000/8766, the main
     DF tree, the live state dir).
  2. At the end of the run — success or failure — tear it down:
     `.venv/bin/python scripts/teardown_scratch.py teardown
     --stack <scratch dir>/stack.json`. It kills by PID, after
     re-verifying each PID's cwd/cmdline still belongs to the
     named stack — and, when a recorded PID is already gone but
     a process still listens on a recorded port (a daemon
     restarted since the stack was recorded), it also stops
     that verified port listener; it refuses any PID that
     resolves to the live stack (resolved live every run,
     never hardcoded PIDs) and verifies every PID gone and
     the ports/display socket free. Never bare
     `pkill -x Dwarf_Fortress` / `pkill -x Xvfb`. Teardown stops
     processes only — it never deletes files, saves, state
     dirs, or worktrees.
  3. PROOF.md states the teardown verification (PIDs,
     gone-confirmed, ports free), the same way it states the
     live proof. A track that never started a scratch stack says
     so in one line instead.
  **HANDOVER RULE: after a VM replacement EITHER the supervisor
  brings the stack up OR the coordinator runs the manual recovery
  — never both.** They would fight for :99 / RPC 5000 / port 8766.
  The supervisor is the default; the manual path (recover.sh +
  reload_fort.py + dfh.py start) is the fallback only, for when the
  target is inactive AND the supervisor cannot bring the stack up.
  **Do not start the target while manual Xvfb/DF/daemon processes
  are running** — the units would fight them for :99 and RPC 5000.
  Run the install script (it hands over) or stop the manual
  processes first. **Requested reloads:** the eval suite may ask the
  supervisor to load a different save for ONE restart (e.g. the S0
  anchor for a benchmark tier) instead of the pinned save: write one
  line holding the full reload command (argv, no shell) to
  `~/.config/df-agent-harness-scratch-s2/reload-request` (atomically,
  temp + rename), then `systemctl restart urist-df-main.service`. run_df
  consumes the request once (delete on read) and ignores it when
  stale (>30 min), so a later crash recovery always falls back to
  the live-save pointer (a requested reload never moves it).
  Never kill DF behind the supervisor to load
  another save: run_df relaunches the pointer save and the daemon
  stops while it does (observed 2026-11-28: both eval baselines
  failed that way).
  /etc survives a reboot but NOT a VM replacement: after a replacement,
  run recover.sh, then install-supervisor.sh. (recover.sh's apt
  step is proxy-aware and time-bounded since 2026-12-11: the
  environment proxy — sudo strips it, and apt's configured
  proxy has no credentials, which hung `apt-get update` >7 min
  at resume — is passed via a 0600 temp apt config, never
  logged, and each apt call is timeout-bounded so recovery
  proceeds to the deblibs fallback.) **Verified 2026-11-27
  ~13:09 PT: a real VM replacement wiped /etc/systemd units, /tmp, and
  the running stack; recover.sh + install-supervisor.sh restored it
  end to end in minutes (RECOVER-OK, HANDOVER-OK, fort reloaded at
  tick 115166 with drink 97 — identical to pre-reboot).** A full VM
  reboot test (plain reboot, no replacement) has NOT been done yet:
  /etc survives a reboot by design, so the units should survive one,
  but no real reboot has happened since the supervisor was installed,
  so do not claim reboot-proof until one does.
- **The M1 model:** DeepSeek V4.1 Flash via Free Pi, model id
  `deepseek-v4.1-flash-1017`, JWT at `~/.free-pi/agent/jwt.txt` (0600).
  Free Pi is the weak link (IncompleteRead, HTTP 429 "concurrent" when
  two drivers collide). Not a harness bug. If a model call fails with
  401, surface it as a hard error, never stall silently.
- **Git identity is not global.** Commit with
  `-c user.name=nordicnode -c user.email=nordicnode@users.noreply.github.com`.

## Live-verification discipline (non-negotiable)

- **No shortcuts.** A thing is either working, verified live against the
  real game with the real game mechanics, or it is not done. A mock or a
  unit test alone is not verification. Nothing unverified gets pushed.
- **Fix the root cause, not the symptom.** The proper fix, not a bandage.
  If the proper fix is bigger than the quick one, do the proper fix.
- **Address the issue, do NOT sidestep it.** Do NOT route around
  `queue_job`, do NOT avoid workshop jobs, do NOT make the model stop
  queueing jobs. Auto-recovery is a safety net, not the fix.
- **dig-now is NEVER an acceptable dig mechanism.** Digging goes through
  the harness's dig action with real designations, verified live.
- **Everything through the harness API.** No UI keystrokes or screenshots
  for game actions. Embark and save-load keystrokes are pre-game setup,
  quarantined — they are the only exception.
- **Do NOT modify dfkit.** It is a read-only reference at most.

## Uniform acceptance criteria (Mikey, 2026-11-27 ~19:20 PT)

One consistent bar across all harness work, not a different pass mark
per area. A thing is either working, verified live against the real
game with real mechanics, or it is not done. No weaker pass for any
area; every closed item cites its proof. No exceptions, no "mostly
works".

- **Any code change, minimum:** (1) live verification against the
  real game with real mechanics; (2) the offline suite green
  (the AGENTS.md offline invocation, not an improvised one);
  (3) the pre-push self-review gate passed and logged;
  (4) ruff clean. A mock or a unit test alone is not verification.
- **Diary entries:** validator pass PLUS an independent re-check
  under both bars (dwarf-focus, events-not-stats). The validator
  passing 13/13 means "no checkable number is wrong", not "the
  entry is right".
- **Design docs:** the UNVERIFIED marks with their live-verification
  bars. A doc is design-complete when written; it is proven only
  when its UNVERIFIED marks are cleared live.
- **Gap items:** the "what would prove it fixed" bar from the gap
  review, proven live. The gap register
  (`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/gap-register.md`)
  is the record: every item OPEN / IN PROGRESS / CLOSED with proof
  cited / DEFERRED with a reason. Nothing is dropped silently; an
  item that cannot be closed gets logged with the reason. Every
  future gap review re-checks the previous items' status and
  reports what changed.
- **A claim without proof stays open.** A code reference, a commit
  hash, or a docstring is not live proof. If the audit finds an
  item closed on a weaker bar, it is reopened in the gap register
  with the missing proof named.

## The M1 workflow

M1 is done (a full in-game day with a brew that completed and raised
drink), but it is still the workflow for every live run.

1. **Clean base.** The pristine base is
   `saves-clean/region2-00125-04-01-clean/`. Restore it by copying it
   into the save dir first — **never let the game play the backup dir
   directly** (its autosaves would overwrite the only clean copy):
   `rm -rf third_party/df_47_05/data/save/region2-00125-04-01 && cp -r saves-clean/region2-00125-04-01-clean third_party/df_47_05/data/save/region2-00125-04-01`
   (Remove the destination first — a bare `cp -r` into an existing save
   folder nests the copy inside it instead of replacing it.)
2. **Reload explicitly:**
   `.venv/bin/python scripts/reload_fort.py region2-00125-04-01 --exact`
   Verify the game loaded paused, on the clean base's date (125-04-01),
   with drink >= 10. GUARD 2 refuses a save with drink < 10 unless
   `--force` is passed. Re-verify the pause stuck shortly after load.
3. **Run:** `.venv/bin/python scripts/m1_driver.py` (default: 1 day =
   1200 ticks, 8 decision ticks, max 6 actions per tick). A failed model
   call or action ends the TICK, never the run. Stall handling: sharper
   prompt at 3 idle ticks, run the snapshot's suggestion as fallback at 6.
4. **Pre-flight guards** (in the driver, do not weaken them): game paused,
   drink >= 10, citizens > 0, daemon loop paused; refuse with exit 2.
   Verify paused on exit.
5. **Run-log review after every M1 run.** Read `logs/m1-*.jsonl` for idle
   ticks and why, repeated failed actions, log field errors, guidance
   gaps. Log "no new issues" when there are none. The game runs at ~7 FPS
   on this VM — a brew takes ~2600 game ticks of wall-clock waiting, so a
   job still queued after a few hundred ticks is not a stall.

## Push rules

- Only committed, verified work. Fetch first. **Never force-push.**
  Never discard commits. Commit with tests.
- **Pre-push self-review gate (standing rule, Mikey 2026-11-27).**
  Before ANY push, the authoring agent must re-read the full diff
  as a critic — not as the author — and check: every function taking
  untrusted input (model replies, HTTP bodies, Lua JSON) validates
  types; every error path ends the right thing (tick vs run, 400 vs
  502); no duplicated blocks; no stale comments or docs; every new
  public endpoint has an OFFLINE test that hits it, not only a live
  test. Log the gate in the coordinator log for each push
  ("pre-push review done, no issues" or the findings). A push
  without the gate logged is a process violation.
- **Merge gate: the track's scratch stack is down.** Before
  merging a track, the coordinator runs
  `.venv/bin/python scripts/teardown_scratch.py check --stack
  <track's stack.json>` (path from the track's PROOF.md). Exit
  0 = down, proceed; exit 1 = still up, do not merge — tell the
  track to tear down; exit 2/3 = bad stack file / refused (a
  recorded PID is live or does not belong to the stack) — do not
  merge, investigate by hand. The check kills nothing.
- **Malformed-input test rule (standing rule, Mikey 2026-11-27).**
  Any function parsing untrusted input gets a malformed-input test
  table (parse_model_reply was the first: non-dict kwargs, non-list
  actions, prose-wrapped JSON, fenced blocks). Apply the same rule
  to HTTP body coercions and Lua JSON consumers as they are touched.
- The daemon owns the clock; the agent owns decisions. Agent tools never
  include pause/unpause.
- The no-stop mandate: do not stop at a milestone, commit, or handoff.
  Work stops only when a fort plays itself end to end with no
  intervention, or when Mikey says stop. When your run ends, your
  successor starts immediately — leave the state (game, daemon, log)
  clean and written up.

## Coordination

Another agent (the voice-call delegate) sometimes works the same live
game in parallel. Before any live work, verify the quiet window: no
pytest, no second daemon, no other M1 driver running. If the other actor
appears, stop, log exactly what it did, and flag it to the parent — do
not fight it. The parent serializes by killing its pytests.

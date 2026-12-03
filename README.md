<p align="center">
  <img src="assets/logo.png" alt="Urist logo: a dwarf face from Kruggsmash's Dwarf Fortress tileset" width="220">
</p>

<p align="center"><sub>Logo glyphs from <a href="https://i.imgur.com/SVAmWwD.png">Kruggsmash's tileset</a>; built by <code>assets/build-logo.py</code>.</sub></p>

# Urist

A harness that lets any AI play Dwarf Fortress fortress mode through an API.
It reads the fort's state, turns it into structured JSON and readable text,
lets the AI act through the API, and reports events as they happen. The AI
has no vision and no keystrokes: everything goes through the harness.

Pinned to **Dwarf Fortress 0.47.05** with **DFHack 0.47.05-r8**.

## Status

**M1 is done:** the AI played a full in-game day, built a still, and brewed
drink that completed and raised the fort's drink stock. Day-tier runs score
a mean of 89.9 (9 of 10 valid); a single comparison day on qwen3.6-35b
scored 92.8.

**S1 is the live fort.** The earlier fort fell, so play moved to S1, a
fresh fort from seed 20261128 (forested, flux and shallow metal): seven
dwarves in year 1052, after a human invasion killed eight, gathering and
digging down through the soil toward stone. S1 was verified before it became the live fort — two generated
forts from the seed agree on every checked field (42 matches, 7 citizens,
drink 60, year 1050). S2 through S6 are not verified yet.

**The model is in the live loop.** The flip landed on 2026-12-02: the
model decides every tick on the live fort, and the rule engine drops to
fallback — it takes any tick the model fails, inside a 30-second budget,
with a circuit breaker and a provider fallback (FreeInference
deepseek-v4-flash, falling back to Free Pi deepseek-v4.1-flash-1017).
The live model switched from Qwen to DeepSeek the same day, on a
reliability call: FreeInference's own uptime logs show DeepSeek at 99%+
while Qwen was barely 50%. The M1 driver stays the controlled eval;
the live fort is where the chosen model actually plays.

What is built, all verified against a live game:

- **Observation** — full fort state as structured JSON and readable text:
  dwarves, stocks, buildings, jobs, reports, map, designations.
- **Actions** — dig, chop, gather, build, manager orders, labors. Each
  action is checked before and after it runs.
- **Events** — a watcher inside the game fires on deaths, job completions,
  reports, invasions, and new arrivals, and streams them to the AI.
- **Planner and daemon** — a goal-driven planner and a daemon that owns
  the game loop, so the fort keeps playing tick after tick. The loop's
  pending work is visible (counts, ages, top items per goal), verification
  is batched to one postcondition collect per tick, and each goal domain
  gets its own action budget with aging, so low-priority work cannot
  starve.
- **Diary** — one AI-written entry per in-game day (see below). Writing
  is currently paused, so entries are frozen where they stand.
- **Placement and material awareness** — scored build sites, and exact
  have/need numbers for every job, read fresh from the game.
- **Digging that learns from the game** — the digger will not designate
  a tile a building stands on (the embark wagon lands on the derived
  stair tile, and the old tile is never retried). A dig that would open
  a new surface entrance or breach a cavern is refused unless the AI
  explicitly allows it.
- **Dialog handling** — blocking modals are dismissed programmatically,
  never by keystrokes, including the main menu and the nobles list. A modal that asks the player to decide something,
  a trade or a meeting, is refused and named, never answered for the
  player.
- **Decisions page** — every decision the loop makes is listed with its
  outcome and who decided it, at `GET /v1/decisions` and as a page.
- **Wiki lookup** — the AI can ask the Dwarf Fortress wiki during a run.
- **Embark** — seeded world generation to a verified fort, with seed
  screening (`scripts/embark.py`, `scripts/screen_seeds.py`,
  `docs/EMBARK.md`).
- **Scoring** — a run is scored on survival, lives, wealth, needs,
  growth, competence, threats, plus milestones (`docs/SCORING.md`).
- **Supervisor** — systemd units bring the stack back
  (`systemd/`, `scripts/install-supervisor.sh`). After a VM replacement,
  `scripts/recover.sh` plus the install script restores it; that path
  has been exercised repeatedly. A plain reboot has not been tested yet.
  The live fort currently runs on a machine that does not get replaced,
  so the supervisor is the recovery path, not the daily driver.
- **MCP server** — the same API as six tools (observe, act, query,
  catalog, wiki_search, journal) over stdio (`docs/MCP.md`,
  `scripts/dfh-mcp`).

What is not built yet: a fort that plays itself end to end with no
intervention, over in-game years. That is the goal.

Not yet proven live: trading, military, traps, fortress history, and the
self-checks (loop detector, postcondition verifier, suspended-job
diagnoser, watcher continuity) are written, but each still owes its live
proof. Hospital and wells are written and waiting to merge. The same
goes for the newest dig, construction and stock fixes — a dig the game
cancels reported as a cancel, deep digging advancing on what the rock
looks like, any idle dwarf taking a construction job, bed stock
counting only placeable beds, stocks excluding built-in material, and
forbidding and unforbidding items: written and deployed, live proof
still owed.
Lever linking works live in 0.47.05 — the `LinkBuildingToTrigger`
job, worked by a mechanic with two mechanisms, linked a lever to
a door on the scratch fort (2026-11-30) and two pulls moved the
door closed → open → closed. The planner wiring is in place
(plan_link returns the job-creation steps; pull_lever, link_lever
and build_lever actions; the Lever snapshot section) — the wiring
itself still owes its live proof on the scratch fort after merge.

## How it works

Four layers:

| Layer | What it does |
| --- | --- |
| **Observe** | Reads the game through DFHack RPC and returns the fort as JSON and readable text. Raw values are interpreted into plain state, stable lists are compressed to diffs, and what needs attention comes first. |
| **Act** | A typed action catalog. Every action names its parameters, legal values, preconditions, and expected effects, and verifies the result in the game. |
| **Events** | A watcher inside the game emits events as they happen. The AI is pinged instead of polling blindly, and the game pauses first on a threat. |
| **Plan** | A daemon drives the loop: observe, decide, act, verify, repeat. The model decides each tick; the rule engine is the fallback that takes any tick the model fails. Goals are ordered by survival first, and every decision is journaled. |

The AI never touches the game directly. It has no vision and no
keystrokes: everything goes through the harness API.

The per-tick snapshot is an index into the full state: it always names
what exists, with ids, and the AI pulls full detail for anything it
needs. Budgets: snapshot target 30K tokens, warning 60K, compaction
100K, never over 140K.

## The diary

At the end of every in-game day, the AI writes one entry about the fort:
what happened, who did it, how the dwarves are doing, and what is left
open. Each entry is built from a per-dwarf feed (mood, stress, wounds,
needs, job, relationships, what changed that day) plus recent entries
and open threads, so the story arcs across days. Every claim must trace
to a recorded event, decision, or observation; an eventless day honestly
says nothing happened. Entries live in `diary.md` in the daemon's state
directory (`~/.config/df-agent-harness/diary.md`); `diary.html` next to
it is a self-contained reader.

Writing is currently paused, so no new entries are being added.

## Quickstart

Requirements: Linux, Python 3.12, Dwarf Fortress 0.47.05, DFHack
0.47.05-r8, and Xvfb. Full setup, with exact download URLs and
checksums, is in [docs/SETUP.md](docs/SETUP.md). After a VM
replacement, `scripts/recover.sh` is the recovery route.

```sh
git clone https://github.com/nordicnode/urist.git
cd urist
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Put a DF 0.47.05 install with DFHack r8 in `third_party/df_47_05/`
(see [docs/SETUP.md](docs/SETUP.md)), then:

```sh
# Observe the fort once
.venv/bin/python scripts/dfh-observe.py

# Start the daemon (HTTP API on 127.0.0.1:8765)
.venv/bin/python scripts/dfh.py start

# Check it
.venv/bin/python scripts/dfh.py status
```

Any model can drive it. Pick a provider and model with the driver's
`--provider` and `--model` flags (see `.venv/bin/python
scripts/m1_driver.py --help`); nothing in the harness depends on one
provider. The live default is DeepSeek V4 Flash through FreeInference
(free), falling back to Free Pi DeepSeek V4.1 Flash.

## The agent protocol

The daemon serves HTTP on `127.0.0.1:8765`, bearer token in
`~/.config/df-agent-harness/token` (`/v1/health` needs no auth):

- State: `GET /v1/health`, `/v1/state`, `/v1/status`, `/v1/snapshot`,
  `/v1/units`, `/v1/unit/{id}`, `/v1/buildings`, `/v1/stocks`,
  `/v1/jobs`, `/v1/items`, `/v1/reports`, `/v1/map`, `/v1/wealth`,
  `/v1/overview`, `/v1/areas`, `/v1/area/{id}`, `/v1/path`,
  `/v1/survey`, `/v1/sites`, `/v1/attention`, `/v1/slice`,
  `/v1/column`, `/v1/pause`, `/v1/cursor`
- History and memory: `GET /v1/journal`, `/v1/diary`, `/v1/history`,
  `/v1/memory/summary`, `/v1/memory/why/{id}`, `/v1/goals`,
  `/v1/goals/{id}`, `/v1/tasks`, `/v1/tasks/{id}/plan`
- Lookup: `GET /v1/catalog`, `/v1/catalog/{name}`, `/v1/wiki`,
  `/v1/wiki/{page}`
- Events: `GET /v1/events` (server-sent events, plus JSON)
- Actions: `POST /v1/actions/{dig,chop,gather,build,deconstruct,stockpile,order,queue-job,labor,pause,...}`,
  `POST /v1/tasks/{id}`, `POST /v1/goals`, `POST /v1/goals/{id}/done`,
  `DELETE /v1/goals/{id}`
- Control: `POST /v1/control/quicksave`, `/v1/control/advance`,
  `/v1/control/advance-clock`, `/v1/control/diary`,
  `/v1/control/daemon/pause`, `/v1/control/daemon/resume`,
  `GET /v1/control/daemon`

## Project layout

```
src/dfagent_harness/   the harness: observe, actions, events, planner,
                       daemon, server, assembler, store, diary, dwarves,
                       dialogs, materials, placement, sites, wiki,
                       loop_detector, postcondition, suspended_job,
                       watcher, trade_screen, trading, military, traps,
                       history, perf, scoring, evaluation, freeinference
src/dfagent_harness/mcp/  MCP server: observe, act, query, catalog,
                       wiki_search, journal
src/dfagent_harness/lua/  Lua helpers run inside the game via DFHack
src/dfhack_rpc/        minimal DFHack RPC client (stdlib + protobuf)
scripts/               CLIs: dfh (daemon), dfh-observe, dfh-act,
                       dfh-events, dfh-mcp, m1_driver, eval_run,
                       reload_fort, embark, generate_scenario,
                       screen_seeds, score_run, recover.sh,
                       install-supervisor.sh
scripts/supervisor/    run_df.py — systemd wrapper: reload + watch one DF
systemd/               urist-*.service + urist-stack.target (boot supervisor)
docs/                  setup and protocol (SETUP, PROTOCOL, OBSERVE,
                       ACTIONS, EVENTS, DAEMON, PLANNER, DIALOGS,
                       EMBARK, SCORING, EVALUATION, MCP, HISTORY),
                       design docs per system (TRADING, MILITARY,
                       FARMING, STOCKPILES, LABOR, KITCHEN, MIGRANTS,
                       HARNESS_ROLE, MISTAKES, and the industry set)
tests/                 unit tests plus live tests against a running fort
third_party/df_47_05/  DF + DFHack install (gitignored)
third_party/downloads/ original tarballs (kept, never re-download)
saves-clean/           pristine clean-base save (gitignored, local only)
logs/                  M1 run logs (m1-*.jsonl)
```

## Roadmap

1. ~~Planner and daemon live on a real fort, keeping it alive through a
   full in-game day.~~ **Done (M1).**
2. ~~Embark from a seeded world to a verified fort.~~ **Done (S1
   verified).**
3. ~~Scoring that benchmarks models on the same start save and tick
   budget.~~ **Done for 1-day runs** (`docs/SCORING.md`); longer runs
   are queued.
4. ~~An MCP server over the same API.~~ **Done** (six tools).
5. The model plays the live fort itself, with the rule engine as
   fallback. **Live** — the flip landed 2026-12-02: the model decides
   every tick on S1, with the rule engine as fallback.
6. Verify scenarios S2 through S6 the same way S1 was verified.
7. A fort that plays itself for in-game years: threats, trade, strange
   moods, military, farming, and everything else fortress mode holds.

## License

MIT. See [LICENSE](LICENSE).

## Links

- [Dwarf Fortress](https://www.bay12games.com/dwarves/) — the game, by Bay 12 Games
- [DFHack](https://github.com/DFHack/dfhack) — the modding API this harness drives
- [Dwarf Fortress Wiki](https://dwarffortresswiki.org/) — the game's documentation
- [FreeInference](https://freeinference.org) — Urist's live model, DeepSeek V4 Flash, runs through FreeInference, a free OpenAI-compatible API run by Harvard SEAS MadSys Lab

<p align="center">
  <img src="assets/logo.png" alt="Urist logo: a dwarf face from Kruggsmash's Dwarf Fortress tileset" width="220">
</p>

<p align="center"><sub>Logo glyphs from <a href="https://i.imgur.com/SVAmWwD.png">Kruggsmash's tileset</a>; built by <code>assets/build-logo.py</code>.</sub></p>

# Urist

A harness that lets any AI play Dwarf Fortress fortress mode on its own.
It reads the fort's state, turns it into structured JSON and readable text,
lets the AI act through an API, and reports events as they happen. The AI
has no vision and no keystrokes: everything goes through the harness.

Pinned to **Dwarf Fortress 0.47.05** with **DFHack 0.47.05-r8**. That version
is a deliberate choice, not a limitation.

## Status

**M1 is done:** the AI played a full in-game day, built a still, and brewed
drink that completed and raised the fort's drink stock. Day-tier runs score
a mean of 89.9 (9 of 10 valid); a single comparison day on qwen3.6-35b
scored 92.8.

**S1 is verified:** two generated forts from seed 20261128 agree on every
checked field (42 matches, 7 citizens, drink 60, year 1050). S2 through S6
are not verified yet.

What is built, all verified against a live game:

- **Observation** — full fort state as structured JSON and readable text:
  dwarves, stocks, buildings, jobs, reports, map, designations.
- **Actions** — dig, chop, gather, build, manager orders, labors. Each
  action is checked before and after it runs.
- **Events** — a watcher inside the game fires on deaths, job completions,
  reports, invasions, and new arrivals, and streams them to the AI.
- **Planner and daemon** — a goal-driven planner and a daemon that owns
  the game loop, so the fort keeps playing tick after tick.
- **Diary** — one AI-written entry per in-game day (see below).
- **Placement and material awareness** — scored build sites, and exact
  have/need numbers for every job, read fresh from the game.
- **Dig gates** — a dig that would open a new surface entrance or breach
  a cavern is refused unless the AI explicitly allows it.
- **Dialog handling** — blocking modals are dismissed programmatically,
  never by keystrokes. A modal that asks the player to decide something,
  a trade or a meeting, is refused and named, never answered for the
  player.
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
- **MCP server** — the same API as six tools (observe, act, query,
  catalog, wiki_search, journal) over stdio (`docs/MCP.md`,
  `scripts/dfh-mcp`).
- **Fortress history** — one record per season, markdown and JSON, in
  the daemon state dir (`GET /v1/history`, `docs/HISTORY.md`).
- **Self-checks** — a loop detector, a postcondition verifier, a
  suspended-job diagnoser, and watcher continuity across reloads. Each
  watches the planner's own work and reports instead of acting silently.

What is not built yet: a fort that plays itself end to end with no
intervention, over in-game years. That is the goal.

In progress: trading, military, hospital, traps, and wells modules are
written and merging; each still owes its live proof. Lever linking has
no DFHack route in 0.47.05, so linking a lever to a device is blocked
until a real route is found.

## How it works

Four layers. Each layer is verified against a live game before the next
is built:

| Layer | What it does |
| --- | --- |
| **Observe** | Reads the game through DFHack RPC and returns the fort as JSON and readable text. Raw values are interpreted into plain state, stable lists are compressed to diffs, and what needs attention comes first. |
| **Act** | A typed action catalog. Every action names its parameters, legal values, preconditions, and expected effects, and verifies the result in the game. |
| **Events** | A watcher inside the game emits events as they happen. The AI is pinged instead of polling blindly, and the game pauses first on a threat. |
| **Plan** | A daemon drives the loop: observe, decide, act, verify, repeat. Goals are ordered by survival first, and every decision is journaled. |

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

## Design principles

- **AI-agnostic.** Any model, any provider. The protocol is the
  interface.
- **Everything through the API.** No screenshots, no simulated
  keystrokes for game actions.
- **Live-verified, or it does not count.** Every step is tested
  against a running fort before the next one is built. Offline tests
  alone never prove a feature.
- **The AI starts knowing nothing about Dwarf Fortress.** The harness
  teaches it: composed tasks that encode the game's causal chains,
  failure diagnoses that say what went wrong and how to fix it,
  briefings when a new situation appears, and a wiki it can ask.
- **The AI must remember what happened and why.** Events carry their
  causes, decisions carry their outcomes, and failures are recorded so
  the same mistake is not repeated.
- **Built for small context windows.** The harness pushes only diffs
  and a small snapshot each tick; the AI pulls full detail on demand.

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
provider.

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
                       watcher, trade_screen, history, perf, scoring,
                       evaluation, freeinference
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
5. Verify scenarios S2 through S6 the same way S1 was verified.
6. A fort that plays itself for in-game years: threats, trade, strange
   moods, military, farming, and everything else fortress mode holds.

## License

MIT. See [LICENSE](LICENSE).

## Links

- [Dwarf Fortress](https://www.bay12games.com/dwarves/) — the game, by Bay 12 Games
- [DFHack](https://github.com/DFHack/dfhack) — the modding API this harness drives
- [Dwarf Fortress Wiki](https://dwarffortresswiki.org/) — the game's documentation

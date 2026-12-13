# HISTORY.md: the fortress history, what it is, and the bar it has to meet

The history is the fort's own long record: one small file per in-game
season, markdown plus JSON, in the daemon state dir. The diary is one
entry per day, written as the overseer. The history is one record per
season, written as a ledger: population, stocks, what happened, what
was built, what jobs completed and failed. It exists so the model can
look back further than the diary's recent entries, and so the user can
read a season at a glance without opening a run log.

## File layout

Records live in `history/` under the daemon state dir
(`~/.config/df-agent-harness/history/` by default, the same dir that
holds `diary.md`):

```
history/125-spring.md
history/125-spring.json
history/125-summer.md
history/125-summer.json
```

The JSON file is the source of truth. The markdown file is rendered
from it, so the two can never disagree: the writer builds the record
once, writes the JSON, then renders the markdown from the same dict.
A season file is named `{year}-{season}.md` / `.json`, season in
lower case: `125-spring`, `125-summer`, `125-autumn`, `125-winter`.

## Record shape

One record per season, JSON:

```json
{
  "version": 1,
  "year": 125,
  "season": "Spring",
  "tick_start": 0,
  "tick_end": 100799,
  "partial": false,
  "population": {"start": 7, "end": 9},
  "stocks": {
    "start": {"drink": 60, "food": 0, "wood": 3},
    "end": {"drink": 64, "food": 93, "wood": 86}
  },
  "events": [
    {"kind": "arrival", "tick": 12345, "dwarf": "Moldath",
     "detail": "Moldath arrived as a migrant"},
    {"kind": "death", "tick": 54321, "dwarf": "Urist",
     "detail": "Urist died: bled out"}
  ],
  "buildings": [{"kind": "Still", "count": 1}],
  "jobs": {"completed": 41, "failed": 2, "by_type": {"brew": 12}},
  "eventless": false,
  "summary": "Spring 125: 7 to 9 citizens, drink 60 to 64; 1 arrival, 1 death."
}
```

Fields:

- `year`, `season`: the DF calendar year and season. A season is
  three months: Spring is Granite, Slate, Felsite; Summer is
  Hematite, Malachite, Galena; Autumn is Limestone, Sandstone,
  Timber; Winter is Moonstone, Opal, Obsidian. One season is 100,800
  game ticks.
- `tick_start`, `tick_end`: the year_tick bounds of the record. A
  complete season runs from its first tick to its last. A partial
  record ends at the tick the run stopped.
- `partial`: true when the record covers only part of the season,
  written at run end. A partial record is replaced by the complete
  record when the season finishes. A complete record is never
  overwritten by a partial one, and a complete record is never
  overwritten by another complete one: a second complete write for
  the same season is an error, not a silent replacement.
- `population`: citizen count at the season start and end. Either
  may be null when there is no evidence; a null is never written as
  zero.
- `stocks`: drink, food, wood at season start and end. A stock with
  no evidence is null, never zero. The counts are the same fields
  the diary ledger uses (`drink_units`, `food_units`, `wood_units`
  from the observe snapshot).
- `events`: the season's notable events, in tick order. Each event
  has a kind, a tick inside the season, and a plain detail string.
  An event names the dwarf where the record does. The kinds are:
  `birth`, `death`, `arrival`, `departure`, `mood`, `siege`,
  `trade`, `caravan`, `liaison`, `completion`, `cancellation`,
  `distress`. A kind outside that set is rejected at build time.
- `buildings`: buildings created during the season, by kind and
  count. Only buildings the game actually created.
- `jobs`: jobs completed and failed during the season, with an
  optional per-type breakdown. `by_type` is a subset, not a
  reconciliation: it is not required to sum to `completed`.
- `eventless`: true when the season has no events. An eventless
  season is recorded honestly, in both files: the markdown says
  "Nothing notable happened this season." No event is ever invented
  to fill a quiet season.
- `summary`: one line, derived from the record's own numbers. It
  states the population change, the stock change, and the event
  counts. It is not prose and it is not the model's words.

## How a record is written

The writer is `history.py` in `src/dfagent_harness/`. It is pure
logic over plain data: it takes no daemon, no store, no game read.
The daemon builds the season's inputs from what it already has
(the observe snapshot stocks, the store's deaths, the journal, the
day events) and hands them to the writer.

The write happens at two points, both in the daemon:

- **Season boundary.** The daemon tracks the current season key
  (year, season). When a planner tick lands in a new season, the
  season that just ended gets its record. Wired 2026-12-09 (the
  wiring point below was stale): `Daemon._write_season_if_ended`
  asks the tracker whether a season ended and calls
  `_build_season_record` for it (daemon.py); LP-8 makes a restart
  that spans two boundaries close both.
- **Run end.** When the daemon stops, the current season gets a
  partial record (`partial: true`), so a run that ends mid-season
  still leaves a record. The partial record is replaced when the
  season completes. Wired: `Daemon.stop` builds it from the last
  full collect with `partial=True` and the current tick as
  `tick_end` (daemon.py), best-effort — a failed write never aborts
  shutdown.

The write is atomic (temp file plus rename) and never kills the
tick: a failed history write is logged in the journal and the tick
goes on. A failed write never blocks the diary, the planner, or the
game.

## Rewinds: records past the fort's season are void

When the fort is rewound to an earlier save, season records past
the fort's season describe a timeline that no longer exists, and
the daemon deletes them on its rewind path (LP-24,
`history.void_season_records_after`, called from
`Daemon._check_rewind_from_status` in daemon.py — at daemon start
and on every planner tick, before any season write; proof bar in
INTEGRATION-LP24.md). A record is void when its season is strictly
after the fort's current season, or when it IS the current season
and is complete: a complete record is written only when the fort
leaves a season, so one for the current season is always stale,
and keeping it would block the real complete write forever (a
complete record is never overwritten). A partial record for the
current season is kept — it is overwritten by the next run-end
partial or the season-end complete write, so it self-heals — and
earlier seasons are kept whole. After voiding, the season tracker
is reset and re-seeded from the surviving records, so it never
holds a season the fort has not reached. The voiding is journaled
as `rewind_void`; a corrupt history file blocks only the season
side (the void fails safe and voids nothing) while the diary side
still runs. The history route reads the records from disk, so a
voided record disappears from `GET /v1/history` at once. Note the
calendar: 129-04-22 is 22nd of Hematite, i.e. SUMMER — a rewind
there voids the Summer 129 complete record as well as Autumn 129,
and keeps Spring 129.

## What counts as an event

An event is a thing the record actually shows: a death the store
recorded, an arrival the event bus saw, a caravan the reports
announced, a mood the game raised, a siege the detector flagged, a
trade that completed. The writer takes the event list it is given
and validates every entry; it never adds events of its own, and it
never guesses a cause. A death with no recorded cause is written
with no cause, not with a plausible one.

Routine work is not an event. A dwarf drinking, eating, or sleeping
is not notable. A job completing is an event only in the aggregate:
the `jobs` counts carry it, not one line per job. A season with no
events is not a failure of the record; it is the record.

## GET /v1/history

The history is queryable, never dumped. The endpoint is
`GET /v1/history` with filters:

- `year`: one year, for example `?year=125`.
- `season`: one season, for example `?season=Spring`. A season name
  outside Spring, Summer, Autumn, Winter is a 400.
- `kind`: one event kind, for example `?kind=death`. The response
  keeps only records that contain an event of that kind, and narrows
  each record's `events` list to that kind. The counts (population,
  stocks, jobs) stay whole-season: the filter narrows the events,
  not the numbers.
- `dwarf`: one dwarf, by name or unit id, for example
  `?dwarf=Moldath` or `?dwarf=42`. The response keeps only records
  with an event naming that dwarf.
- `limit`: how many records to return, most recent last. The default
  returns every matching record.

The response is `{"records": [...], "count": n}`. A missing history
dir returns an empty list, never an error: a new fort has no history
yet. A corrupt history file is an error, not a silent skip: hiding a
broken record would hide lost data.

### Yearly rolling summaries (`?summary=year`)

`GET /v1/history?summary=year` returns one rolling summary per year
that has at least one season record:
`{"summaries": [...], "count": n}`, chronologically. `year` narrows
to one year and `limit` returns the last N years; the per-season
filters (`season`, `kind`, `dwarf`) are a 400 against the aggregate,
never silently ignored, as is any `summary` value other than `year`.

A yearly summary is **derived at query time** from that year's
season records (`history.build_year_summary` /
`query_year_summaries`), never persisted: there is no yearly file
to disagree with the season files, and a rewind that voids season
records voids the yearly view with them. It carries the seasons
recorded, `complete` only when all four seasons are present and
none is partial (otherwise `partial: true` and the summary line
names the seasons actually recorded, so a one-season year never
reads as a whole year), population and stocks from the earliest
recorded season's start to the latest recorded season's end (null
where that evidence is null, never backfilled or zero), event
counts by kind, buildings and jobs summed across the year, each
season's own summary line, and a derived one-line year summary.
This is the yearly half of the step-4 remainder (R2-27);
causal linking is below.

### General question retrieval (`?q=`)

`GET /v1/history?q=when+did+Urist+die` answers a general question
from the season records (`history.search_history`), deterministically
— no model, no guessing. The question is tokenised: stopwords
("when", "did", "what", ...) dropped, accents folded (so
"uzolonul" finds Uzolònul), plurals stripped, and question words
mapped to the record's vocabulary ("die" → the `death` kind,
"migrants" → `arrival`). A season is a hit only when **every**
term appears somewhere in its record: the summary, season/year, an
event's kind/dwarf/detail, a building kind, a job type, or a
stock/population field that actually has evidence (a null stock
never matches its name). The response is
`{"query": ..., "hits": [...], "count": n}`, hits chronological
(`year`/`season` narrow, `limit` keeps the last N), and each hit
carries its evidence: `matched_terms`, `matched_in` (which fields
matched), and the `events`/`buildings` that matched. A question
nothing matches returns zero hits, never a near-miss. A question
with no searchable terms, and `q` combined with `kind`/`dwarf`/
`summary` (which would narrow a second, ambiguous way), are 400s.
This is the retrieval half of the R2-27 remainder; causal
linking is the section below.

### Causal linking (`?causal=1`)

`GET /v1/history?causal=1` returns links between recorded
events (`history.causal_links`), derived at query time across
every season record — never persisted, so a rewind that voids
records voids their links too. Events are flattened onto one
absolute timeline (year plus year_tick), so a Winter distress
can link to a Spring death. Each effect links to the **nearest**
preceding cause satisfying a rule, never to every candidate:

- `distress_preceded_death`: same unit, distress within one
  season before the death.
- `need_relieved`: same unit, a distress naming a need
  (thirst/hunger/sleepiness) followed within seven days by the
  matching completion (`Drink2`/`Eat`/`Sleep`). A thirsty dwarf
  finishing a bed is not relief and is not linked.
- `mood_outcome`: same unit, a mood followed within one season
  by a completion or cancellation.
- `caravan_visit_outcome`: a caravan followed within one season
  by a trade or departure — the same `caravan_id` when both
  events carry one, otherwise plain sequence.
- `death_during_siege_window`: a death within fourteen days
  after a siege. Temporal only: a candidate, not an asserted
  cause.
- `same_unit_later`: an arrival/birth followed within one year
  by that unit's distress, death, or departure. A precondition
  chain, not an explanation.

Every link carries `relation`, `strength` (`same_unit`,
`same_caravan`, `sequence`, `precondition`, or `temporal_only`),
`basis`, `tick_gap`, and the full cause/effect event refs with
their year/season, so a reader can discount a weak link instead
of mistaking it for a verdict. Identity must be recorded: a
named cause and an id-only effect do not link, because the
record cannot prove they are the same unit. To make that
identity exist, the daemon's season-event mapping preserves it:
a completion's `worker_id` becomes `unit_id`, a caravan's id
becomes `caravan_id`, `citizen_new` (a migrant joining) maps to
`arrival` alongside non-citizen arrivals, and a bus event
stamped with another year never lands in this year's record.
Filters narrow the effect (`year`/`season`/`kind`, `dwarf` on
either endpoint, `limit` last N); `causal` combined with `q` or
`summary` is a 400. This is the first causal slice of R2-27;
The producers for every kind are wired in the daemon's
season-event mapping (`_season_bus_events` /
`_season_journal_events`): `strange_mood` → `mood` (the
`dwarf_id`/`dwarf_name` identity preserved), a baby
`citizen_new` (profession "Dwarven Baby") → `birth` with the
baby as the unit, the eventful `invasion` → `siege`, typed
report announcements (`BIRTH_CITIZEN`, `LIAISON_ARRIVAL` and
the diplomat arrivals) → `birth`/`liaison` with the live
phrasings as the untyped fallback (a citizen birth names a
girl/boy; an animal birth is never a citizen birth), and a
journaled ok `trade_confirm` decision → `trade` (a refused
offer is not a trade; no caravan id is journaled, so a trade
links to its caravan by sequence). One happening, one event:
a birth announcement within two days of a recorded baby
birth, and a siege report within a day of an `invasion`, are
the same happening's prose and are dropped. What remains is
any cause the record itself does not show — that stays
uninvented.

### Battle play-by-play (`?battle=1`, R2-30)

A siege replays from records, not reconstruction. Each planner
tick the daemon's battle tracker (`battle.BattleTracker`) observes
the threat assessment and persists change-only events to the
journal (`daemon_events`, full event JSON as detail, deterministic
dedupe key `year:tick:kind:unit-or-tier`): `battle_spawn` per new
hostile (race/pos/distance), `battle_tier` on tier change
(none/far/near/critical, with previous tier, count, nearest
distance), `battle_hostile_gone` when a hostile leaves the map
list (honest label — died/left/captured is not distinguishable),
`battle_clear` when the last hostile leaves, and
`battle_fort_fall` when the last citizen dies with hostiles on the
map (the `game_over` row stays the authoritative fall record).
Citizen deaths (Store, with cause) and shelter decision steps
(journal rows, goal keys `threat:shelter_*` / `threat:seal:*`) are
not re-recorded; `GET /v1/history?battle=1` merges all three
record sets into one chronological replay (`year` narrows,
`limit` keeps the last N; combining with `q`/`summary`/`causal`/
`season`/`kind`/`dwarf` is a 400). Battle and shelter steps also
enter season records as `battle`/`shelter` events via
`_season_journal_events`. Rewind consistency: the tracker seeds
from persisted events at or before the fort clock (restart
mid-siege re-spawns nothing; a rewind reseeds), the replay's
`until` bound is the fort's current clock so void-future rows
never replay, and season records carrying battle events are
voided by the LP-24 sweep like any other.

The endpoint is wired: `GET /v1/history` is in the server's route
table (`server/handler.py`) and served by
`routes_journal.history_read`. The route contract above is pinned by
`tests/test_server.py` (records, `season` and `year` filters, a
non-integer year answered 400), and
`tests/test_documented_routes.py` fails if the route leaves the
table while this page still claims it.

## Model presentation

This section is required by the 2026-11-27 presentation constraint
(GOAL.md, coordinator log 2026-11-27 ~17:47 PT): every new system
must state how its information reaches the model, what it costs,
and what it deliberately does not push. The snapshot stays an
index: counts, exceptions, and diffs only, about 4,700 tokens
typical, never a replacement for full state. Budgets hold (target
30K, warning 60K, compaction 100K, hard cap 140K on a 200K
window), enforced by the assembler's token accountant with its
cut order. No system bolts its own dump onto the snapshot.

The history does not go on the snapshot at all. A season record is
a few hundred tokens, and a fort that has lived for years would
have dozens of them: putting the history on the snapshot would
blow the budget for information the model almost never needs.
Instead the history is queryable: the model asks for it with
`GET /v1/history` when it has a reason to look back (a dwarf's
past, what happened last season, when the last siege was), and the
guidance layer for the season boundary tells it the endpoint
exists. The snapshot carries only one history line: the count of
recorded seasons and the most recent season's summary line, so the
model knows the history is there without paying to read it.

What the model does not get from the history: the diary's prose
(the diary is the story; the history is the ledger), the raw event
log, or the run logs. The history is the middle layer between the
snapshot's index and the diary's narrative, and it stays there.

## What it does not do

- It is not the diary. The diary is one entry per day, written as
  the overseer, about the dwarves. The history is one record per
  season, written as a ledger, about the fort. Neither replaces the
  other.
- It is not a live event feed. The event bus is the live feed; the
  history is written at season boundaries and run end, and it is
  read afterwards.
- It does not diagnose. A death is recorded with its cause where
  the store has one; the history does not re-investigate it. The
  death diagnosis lives in `diagnose.py` and the store.
- It does not keep building history beyond the per-season counts.
  The gap item R3-P1-1 (the store records no building history, so
  the workshop map cannot resolve the Carpenters) is a separate
  store change: the history's `buildings` counts are per-season
  aggregates, not a building registry.

## The gate

A history record lands only when its numbers trace to a recorded
source: the observe snapshot for stocks and population, the store
for deaths, the journal and the event log for the rest. A record
whose numbers cannot be traced is not written; the writer raises
instead of guessing.

## Live-verification bar

UNVERIFIED: the whole system is design plus offline tests. The
marks below clear only on a live run against the real game.

- UNVERIFIED: a season boundary write lands a complete record for
  the season that just ended, with stocks and population matching
  the live snapshot at the boundary, on a real fort.
- UNVERIFIED: a run-end write lands a partial record, and the
  partial record is replaced by the complete record when the
  season finishes.
- UNVERIFIED: `GET /v1/history` returns the recorded seasons with
  the filters working, read from a real daemon state dir.
- UNVERIFIED: an eventless season records honestly in both files,
  with no invented event.
- UNVERIFIED: a death in the season appears in the record with the
  cause the store holds, and an arrival appears with the name the
  event bus saw.

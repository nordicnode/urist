# DIARY.md: the fort diary, what it is, and the bar it has to meet

The diary is one entry per in-game day, written in the first person
as the fort's overseer. It is the fort's own record: what the dwarves
did, what happened to them, how they relate, what the overseer
decided. It is not a report on the numbers. The ledger line below
each entry already carries the numbers.

## How an entry is written

The feed builder (`build_diary_feed` in `src/dfagent_harness/diary.py`)
curates the day's facts: the ledger, one structured record per dwarf,
the day's events from the bus event log and the raw watch log, the
open threads, the last few entries for continuity. The prompt renderer
(`diary_prompt`) turns those facts into plain words with a coverage
block stating what record exists for the day. The model writes the
entry from that prompt (`write_ai_entry`), or the coordinator writes
it directly from the same prompt when Free Pi is down (Mikey's rule,
2026-11-27: an outage changes who writes it, not the standard it has
to meet). `scripts/rebuild_diary.py --ai` rebuilds entries from the
same feed construction. The validator
(`hidden_files/validate_diary.py` in the goal workspace) checks every
checkable number and name against the feed.

## Model presentation

The diary is output-only: entries never go on the per-tick snapshot.
The model reads them on demand with `GET /v1/diary`, and the write
path feeds it the last few entries for continuity when it writes the
next one.

## The gate

No diary entry lands without both: the validator passing on all
entries, and an independent re-check judging the entries under the
bars below. The validator passing means no checkable number is wrong,
not that the entry is right. The re-check is a fresh agent with the
feeds and prompts, not the author. A diary commit follows the
pre-push self-review gate like any other push.

## The event-day bar

A day with events in the record is judged on two bars:

(a) Dwarf-focus. The entry is about the dwarves: what they did, what
happened to them, their moods, stress, wounds, needs, and how they
relate. It leads with a dwarf doing something, or something happening
to a dwarf, or a decision the overseer made and what came of it.
Never lead with a stock, a count, or the ledger. Numbers appear only
as the trace of an event.

(b) Events, not stats. The entry is written from what happened today,
not from the ledger. A count without a name and a deed behind it is
not a sentence. The ledger and the counts are background: they are
there so the writer can check a number, not so they can narrate them.

## The eventless-day bar (relaxed, Mikey's ruling 2026-11-27 ~21:18 PT)

"If there's nothing happening, there's nothing happening. We don't
expect the AI to invent something."

A day with no event in any source is NOT judged by the event bar, and
it is NOT required to have an event on the day. An eventless-day
entry passes if it honestly says nothing happened, or reports only
the dated record: no invented events, no false dating, facts and
voice clean. The "must have an event on the day" requirement is
dropped. What a quiet entry looks like:

1. Facts and voice pass, the same standard as any entry.
2. Every claim is dated to the record it comes from. Ledger changes
are stated as intervals with both endpoint dates, never "today"
without an event. A fact from a dated record carries its date in
the same sentence.
3. Dwarf-focus is unchanged: the entry leads with named dwarves, and
a count appears only inside a sentence about named dwarves.
4. No tally disguised as a story: the short two-or-three-line shape,
no padding to look eventful. A quiet day is two or three lines, then
stop.
5. No invented events, causation, or personification. Coverage is
stated honestly: "no bus record exists for this day", not "live and
recorded nothing".
6. Silence is stated once, in fresh words, not as a refrain. The
usual form is inside a fact sentence ("on the 13th, the last day the
record covers"), never as a sentence about what the writer does or
does not know.
7. A same-day first sighting counts as the day's news. A prior-day
sighting reported a day late is not.

The pass conditions are the honesty ones: no invention, no false
dating, facts and voice clean. The shape points (3, 4) are how a
quiet entry is written, not a second event bar: a short honest
record passes even if the day had nothing in it.

## Coverage: what the record says

The prompt's coverage block states, per source, what exists for the
day. The bus event log and the raw watch log end on different days
(the bus runs to 125-07-08; the watch log ends 125-06-14), and the
per-dwarf samples often end days before the day itself. No rows in a
day is stated as "no bus record exists for this day": the bus is
lossy (on 06-12 it captured 1 of 2 Eat completions), so "recorded
nothing" never proves nothing happened, and "live" means rows around
the day. A day with no record in any source gets the short form:
two or three lines from the decisions and the last dated record,
then stop.

## Names: a name is a detection, not an arrival

A dwarf's name is used only from a record at or before the day. A
name first recorded after the day must not name anything on that day.
The migrants arrived 06-02/06-03, but their names were first recorded
at tick 201600, on the 1st of Limestone. The old 06-12 entry named
Litast Aknûnònul eating on the 12th, when the record had him only as
an unnamed migrant: that is the named bad example, and the prompt
rules carry it. The feed gates file-derived names on
`first_seen_tick` (`read_day_events` resolve), and the Store's names
come only from full samples at or before the day end. A completion
names its worker by id, not by name: name a dwarf in an event only
when the feed names them for that event. Never invent a name for an
unnamed migrant.

The same day bound covers a dwarf's STATE, not only their name: a
relation's mood, stress, and changed flag come only from samples at
or before the day end. A mood first recorded the next day must not
colour this day's entry (LP-8: a relation's "fey" mood from the day
after leaked into the feed). A dead dwarf is absent from the feed
the day after their death tick, in the per-dwarf records, the lite
records, and the open threads alike — their last sample is
pre-death state, and presenting it as today's lists them as alive
days after they died. A baby or child never carries a mood, in any
record: the live feed's "Atîs was in a strange mood" was bad data
(Atîs is a baby), and the record builder strips it where the record
is built, never in the prompt renderer.

## Gap markers: a dated hole beats silent absence

When the feed is too thin to write from — no fresh per-dwarf record,
no usable lite record, no decisions, and no fresh stocks — the day
is skipped, never invented. After a daemon restart or recovery the
store holds no samples for the days the daemon was down, so whole
days skip this way (journal.db diary_errors 3696/3698, after the
#24 recovery) and the diary goes silently quiet. The fix is a dated
gap marker (`write_gap_marker` in diary.py, body starting "GAP — ",
the rebuild's marker format): it names what was missing
(`feed_gap_detail` lists each absent anchor) and says nothing was
invented. A later real entry for the same date replaces the marker,
and the rebuild skips GAP bodies instead of rewriting them with the
model.

A day whose write FAILS gets a marker too, not just a day whose feed
is refused (`write_failure_marker` in diary.py, R3-P2-1): a feed
that cannot be built and a model write that fails — the model call
failing, or the model kept failing validation — both leave a dated
marker naming the failure (`failure_reason` collapses the exception
to one line, never a stack trace). The marker is written by the
daemon's per-day failure handler, best-effort, and never overwrites
an entry the day already has: a failure after the entry landed
leaves the entry in place, and the first marker stands. A marker
carries no ledger line, so it contributes no move to the flatten
scan-back (`_last_published_moves` scans back past it the way it
scans past flat ledgers), and the feed's recent-entries exclusion
covers it — a marker for today never reaches today's prompt, while
a marker for a past day is carried as context, so the model reads
that the previous day has no story instead of inventing one. Diary
disabled (`diary_enabled: false`) writes no marker at all: a day
skipped deliberately is not a failure.

## Rejected text is kept in the journal

A rejected entry never lands as prose, but the text must not vanish:
without it nobody can find out why the model or the worker wrote
something the validator refused. Both diary paths keep it in the
`diary_error` detail, bounded:

- The DeepSeek writer (`write_ai_entry`) raises after its last
  attempt with the validator's message first, then one line per
  distinct rejected text (`_rejected_entry_error`); the daemon's
  per-day failure handler journals that message and the traceback.
- The HAL route (`POST /v1/diary/entry`) returns the validator's
  message to the poster AND journals one `diary_error` row through
  `rejected_text_note`: `HAL diary entry for <date> rejected:
  <reason>; Rejected diary entry (<reason>) — failing sentence:
  <sentence>`. A corrected entry that lands leaves no rejection
  row behind.

The note names the failing sentence when the validator's error
quotes it or names one of its numbers, else the entry's first 500
characters with the cut marked. Identical repeats collapse to one
line with a count. The gap marker still carries only the one-line
reason (`failure_reason`), so a marker never holds model prose.

The rebuild writes no failure marker: its AI write failing keeps
the old entry in place, so the date is not missing and a marker
would destroy a real entry to record a failed rewrite.

## Rewinds: the old future is void

When the fort is rewound to an earlier save, the diary entries past
the rewind date describe a timeline that no longer exists: entries
129-04-23 to 129-07-02 are void once the fort is back at 129-04-22.
They are voided with `void_entries_after` (diary.py), which removes
them and notes the voiding in the diary's preamble so the reader
sees why the diary ends at the rewind date. When the daemon reaches
a voided date again it overwrites the old entry — `write_entry`
replaces by date, never appends alongside — and the prompt never
shows the model the void future: recent entries are only those
dated strictly before the day being written.

The wiring is LP-24 (`Daemon._check_rewind_from_status` in
daemon.py, proof bar in INTEGRATION-LP24.md). It runs in two
places, both idempotent: at daemon start, from a status-only
collect, before the season tracker seeds — this is the half that
covers a paused planner loop, which the tick half cannot reach —
and on every planner tick, from the full collect, before any
snapshot, diary, or season write, so a reload the daemon survived
without a restart is still caught. The check compares the fort's
clock (validated by `clock.parse_clock`; a bad or missing clock
voids nothing and defers to the next tick) against the diary's
last entry (`diary.last_entry_date`, which counts only real DF
calendar dates) and against the season records. A forward run
voids nothing. The voiding reason names the rewind ("fort rewound
to the 129-04-22 save").

The season tracker gets the same treatment on the same path
(`history.void_season_records_after`): records past the fort's
season are deleted, and so is a COMPLETE record for the fort's
current season — a complete record is written only when the fort
leaves a season, so one for the current season is always stale,
and keeping it would block the real complete write forever (a
complete record is never overwritten). A partial record for the
current season is kept: it self-heals on the next write. After
voiding, the tracker is reset and re-seeded from the surviving
records. Note the calendar: 129-04-22 is 22nd of Hematite, i.e.
SUMMER, not Spring as the LP-24 gap row first said — so the
rewind to 129-04-22 voids the Summer 129 complete record as well
as Autumn 129, and keeps Spring 129 (months the rewound fort
already lived through).

## Stocks: intervals, never same-day events

A ledger interval is not a same-day event. The 06-20 ledger says
drink 6 -> 0, but no Drink2 completion is recorded 06-15 to 06-20,
and the stock_low event dates the zero to 06-21 (tick 192076). The
CRISIS line therefore states the interval, never the day: "The last
of the drink ran out during this record (6 at the start, none at the
end)." The event-dated form belongs in the prompt's event list, where
the stock_low event itself carries the date ("Ran out: the last of
the drink ran out today" renders only when the event falls in the
day). The same rule covers every ledger change: both endpoint dates
ride with the fact, and the start value is dated to where it came
from (the 06-20 ledger's 6 is the previous entry's end, the 12th's
number, not the 13th's).

A stock alert and the ledger must agree, or only one of them
reaches the model. The 129-05-18 entry wrote both halves of a
contradiction — "holds seventeen units of food, though the last of
it ran out" — because the stock_low food event at tick 155058 said
0 while the ledger said food 17 (the old food counter and the trend
ledger measured different things; VG-17 fixed the counter). The
feed reconciles them (`_reconcile_stock_alerts` in diary.py): a
"ran out" alert (units 0) is dropped when the ledger end for that
stock is non-zero, and the drop is recorded on the feed
(`dropped_stock_alerts`) instead of hidden. A "running low" alert
(units > 0) is kept — an intraday dip the stock later recovered
from is not a contradiction. The numbers validator is the backstop:
a sentence that names a stock and says it ran out is a zero claim
about that stock, whatever word does the running out ("the last of
it ran out" evaded the old adjacent-word check), and it is rejected
when the ledger end is non-zero.

## First sightings, and what is not ordered

A wound first recorded on a date was not necessarily taken that day,
and not necessarily from before it: first sighting is not the date of
injury. Write "first recorded", never "taken" or "from before", for a
wound's first sighting. Never say one dwarf has been thirsty longer
than another: the feed carries no since-dates for thirst, and the
thirst counters cannot order two dwarves. Ral and Olon both first
crossed the line on the same day, 04-01. Say who is thirsty today;
never rank them by duration.

## Voice

Plain, concrete, dry. Short sentences and long ones mixed. A detail
beats a flourish. Dry humour is welcome when the facts earn it;
archaic phrasing, elegy, and purple prose are not. Write the way a
tired overseer would write at the end of the day: direct, specific,
a little weary, never reaching for effect. No em dashes. Never close
with a summary of the day, a vow about tomorrow, an aphorism, or an
aside about the writing. Never end an entry on the drink-zero fact:
the ledger line already says it.

## Observations channel: story beats (R10 design pass, R2-31)

The audit found observations were distress-only: anything the
game did that was not a decision or a distress diagnostic never
reached the feed as an event. The design pass decides what a
story beat is: a game-originated, edge-triggered event with a
named actor or a fort-level consequence. Two sources, one
channel each, never the same beat told twice:

- Typed bus events -> `day_events.story_beats` sentences,
  rendered "Noted: ..." in the feed prompt: strange mood,
  caravan at depot / departed, invasion, crime, punishment,
  mandate issued / expiring, flood. Excluded by design:
  harness operations, job completions (volume), stock_low and
  dwarf_distress (already rendered), arrivals/deaths (already
  rendered), season_change (the ledger date says it), threat
  (rendered as threats).
- Journal daemon events -> daily-summary observations beside
  the distress sentences: liaison meeting surfaced, flood
  detected / cleared, world announcement captured (game text
  only, harness framing stripped).

A beat-only day is an event day: it lifts the quiet-day cap
and counts in has_events. Malformed payloads degrade to the
kind's generic sentence — never a raise, never an invented
specific. Journal beats are stamped year-local tick + year so
the day filter can place them (flood/liaison rows previously
carried an absolute tick or none and were invisible to the
diary).

## Files

- The live diary: `~/.config/df-agent-harness/diary.md` (and
`diary.html`, regenerated from it).
- Feed and prompt: `src/dfagent_harness/diary.py`
(`build_diary_feed`, `diary_prompt`, `write_ai_entry`,
`_stock_crisis_lines`, `_coverage_lines`,
`_reconcile_stock_alerts`, `write_gap_marker`,
`void_entries_after`, `last_entry_date`); events:
`src/dfagent_harness/day_events.py` (`read_day_events`).
- Rebuild: `scripts/rebuild_diary.py` (`--ai` rewrites from the
same feed construction; `--dry-run` previews the feed).
- Validator: `hidden_files/validate_diary.py` in the goal workspace
(mirrors the rebuild's feed construction, strips the ledger line
first).
- Re-check verdicts: `hidden_files/diary-recheck-N-prompt-*.md`
in the goal workspace.

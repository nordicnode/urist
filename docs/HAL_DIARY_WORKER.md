# HAL diary worker — runner brief (hal-diary-writer)

## What this is

The diary writer is HAL, for a TEMPORARY trial (Mikey
2026-12-06 ~08:45 PT, "just for a while"). The daemon runs
with `diary_writer: "external"` (see `STATE.md` in the
track worktree and the design at
`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/hal-diary-writer-brief.md`):
the daemon serves the day feed and validates/stores the
entry; HAL writes the prose. The trial ends by flipping
config `diary_writer` back to `"llm"` (and `diary_enabled`
back to `true`) — the FreeInference DeepSeek path stays in
the tree, tested, and working; no code restoration is
needed.

## The worker (one visit, every 15 min to start)

A scheduled diary cron spawns a diary worker agent. Each
visit the agent runs, from the repo root on Mikey's machine:

```
.venv/bin/python scripts/hal_diary.py pending \
    --daemon-url http://100.73.234.47:8766 \
    --state-dir ~/.config/df-agent-harness-scratch-s2
```

If nothing is pending, the visit ends. Otherwise, for the
OLDEST pending day only (one day per visit):

```
.venv/bin/python scripts/hal_diary.py feed --date YYYY-MM-DD \
    --daemon-url http://100.73.234.47:8766 \
    --state-dir ~/.config/df-agent-harness-scratch-s2
```

That prints one JSON object: the date, whether the feed is
writable, and the exact prompt messages (system + user) the
DeepSeek writer would have written from — ledger, featured
dwarves with their changes and personal lives, open
threads, recent entries. The agent then:

1. Reads the prompt. If `writable` is false, the day cannot
   be written honestly — GAP it, do not invent it:
   ```
   .venv/bin/python scripts/hal_diary.py gap --date YYYY-MM-DD \
       --reason "<the gap_reason from the feed, in your own words>" \
       --daemon-url http://100.73.234.47:8766 \
       --state-dir ~/.config/df-agent-harness-scratch-s2
   ```
   Then the visit ends.
2. Otherwise writes the entry as narrative prose ABOUT THE
   DWARVES (Boatmurdered-style story, interesting for the
   player, not a stock report): name the featured dwarves,
   carry the open threads forward, keep every number exactly
   as given in the facts — never copy numbers from the
   recent entries, never invent a wound, a death, a
   relationship, or a stock move. A quiet day is two or
   three lines, then stop. Do NOT restate the ledger line
   (the daemon appends it); do NOT write a list.
3. Writes the entry to a file and posts it:
   `{"date": "YYYY-MM-DD", "body": "..."}` — then ends. It
   does NOT wait for anything else.
   ```
   .venv/bin/python scripts/hal_diary.py post --file entry.json \
       --daemon-url http://100.73.234.47:8766 \
       --state-dir ~/.config/df-agent-harness-scratch-s2
   ```
   `post` shape-checks locally, then POSTs. A 200 means the
   entry landed (validated by the daemon, ledger appended).
   A 422 means the daemon rejected it and has ALREADY
   written the GAP marker — read the error, do NOT re-post
   the same text, do NOT hand-edit `diary.md` to force it
   in. The next visit re-feeds the day and may try a
   corrected entry (a later real entry replaces the marker).

## Validator phrasing (learned live 2026-12-06)

The daemon validates with the same validator the DeepSeek path
uses, and it is strict about HOW a number is phrased, not just
whether it is right. Two rejections on the scratch fort:

- Per-dwarf wound counts need the adjacent carrying form, one
  dwarf per sentence: "Aban Godensat carries eight wounds."
  "Aban cleaned all day with eight wounds on him" does NOT bind
  the count to Aban (another dwarf in the sentence, and the
  words between name and number are not a carrying verb) — the
  validator reads it as the fort total and rejects.
- Day-scoped dwarf claims must not share a sentence with a
  totality phrase: "all four of the newly hurt" in a sentence
  containing "in total" is read as an all-time claim. Put day
  claims in their own sentences ("Four new wounds today, across
  four dwarves. The four newly hurt were all in distress.").

When a post 422s, read the error message — it names the exact
claim and the feed's number — fix the phrasing, and post the
corrected entry next visit. Never re-post the same text.

## Cadence math (honest)

A day is 1200 game ticks, ~8 loop ticks, 1–3 min per tick,
so a day turns every ~8–24 min of wall clock. The worker
visits every 15 min and writes one day per visit, so each
ended day is written within about one visit of turning, and
a short backlog (a few days, e.g. after the pause) clears
at one day per visit, oldest first. The cadence can be
tightened later if the backlog grows; it cannot be
tightened below the worker's own cost (each visit is a full
agent turn reading the day's prompt).

## What the worker must NEVER do

- NEVER call FreeInference or Free Pi. The worker is a Muse
  agent writing with Muse reasoning; the provider modules
  are not imported by `scripts/hal_diary.py` and no visit
  may shell out to them (no `freepi`/`freeinference` client,
  no M1 driver call, no `retry_diary.py` — that script posts
  to the provider-backed `/v1/control/diary` route). The
  whole point of the writer is zero provider traffic in
  `external` mode.
- NEVER write `diary.md` or `diary.html` directly, by hand,
  or through any other route. The `/v1/diary/entry` and
  `/v1/diary/gap` routes are the only write path: they
  validate, they guard against overwriting a real entry,
  and they regenerate the HTML reader.
- NEVER post an entry for a day that is not pending, a day
  that has not ended, or a day that already has a real
  entry — the daemon returns 409, and working around it
  would destroy a good entry.
- NEVER invent numbers, names, wounds, deaths, or
  relationships. Every claim traces to the feed; a fact not
  in the feed is not written. When the feed is thin, GAP.
- NEVER decide game actions. The diary worker writes the
  diary only — it reads the day feed and nothing else.
- NEVER expose the bearer token: it is read from
  `DFH_AGENT_TOKEN` or `<state-dir>/token` and must never
  appear in chat, logs, or the entry file.
- NEVER touch the live daemon's config, the decider, or the
  provider code. No cron creation in this track — the
  coordinator/parent creates the diary cron at cutover.

## When HAL is unavailable

Worker fails, cron down, VM down, token expired, daemon
restarted: the diary simply falls behind. Pending days
accumulate (bounded by the sampled range) and the next
working visit clears them oldest first, one per visit. No
day is lost — the feed data stays in the Store/Journal —
and no day is silently skipped: an unwritten day stays
pending until it is written or GAPped. There is no paging
HAL awake.

## Rollback

Flip config `diary_writer` back to `"llm"` and
`diary_enabled` back to `true`, restart the daemon. The
DeepSeek path resumes exactly; the HAL routes return 409
until the mode is flipped back, and the HAL code stays in
the tree, inert, until the trial resumes or is removed.

# INTEGRATION — LLM live play, P3 + P1 (track/llm-liveplay-p3p1)

Base: f2375ba. Offline-only track: no live game, daemon, DF, or
Mikey's machine touched. No decider, planner logic, provider/model
code, diary writer, or tick/execution path changed.

## What changed

### P3 — catalog cap (do first)

`scripts/m1_driver.py` — `CATALOG_MAX_CHARS` 20000 → **32000**,
and the stale comment above it rewritten.

- Why: the compact catalog (detail stripped) is **27,707 chars**
  for 22 actions + 9 tasks at this base, not the 21,618 the
  info-delivery review measured at an older HEAD. Under the old
  20000 cap the driver's drop loop silently omitted **eight**
  actions — `suspend_job`, `set_farm_crop`, `resume_job`,
  `queue_job`, `pull_lever`, `manager_order_remove`,
  `manager_order_create`, `link_lever` — while the prompt still
  told the model the catalog was complete (review L3).
- Deviation from the design doc, stated plainly: the doc's P3
  said raise the cap to **24000** on a measured 21,618. That
  shape is wrong at this base — 24000 still drops four actions
  (`suspend_job`, `set_farm_crop`, `resume_job`, `queue_job`).
  32000 leaves ~4.3K headroom (roughly three more actions).
  The drop loop itself is unchanged (still drops whole actions,
  never mid-string, and names the omitted ones in the payload);
  the guard against a future silent drop is the offline test,
  not a redesign of the loop.
- `tests/test_m1_driver_helpers.py` — new
  `TestCatalogCompleteness` (2 tests): the emitted catalog
  contains every action in `ACTIONS` with no `omitted_actions`
  key (fails on the old 20000 cap — verified by running the same
  path with the constant patched back to 20000: `queue_job` and
  `set_farm_crop` absent), and the compact catalog measures over
  20000 (pins why the old cap was insufficient; if the catalog
  ever shrinks below 20000 the 32000 choice must be re-measured).

### P1 — decisions + events into the snapshot (do second)

`src/dfagent_harness/assembler.py` — `_history` and `_events`
now accept the shapes the producers actually emit, as well as
the display shapes they were first written for:

- `_history`: summary falls back `summary → name → decision →
  action`; outcome falls back `outcome → result → ok flag`
  (`ok`/`failed`/`unknown`). Non-dict rows are skipped.
- `_events`: priority falls back `priority → severity →
  urgency` (`critical/immediate → 0`, `warning/soon → 1`,
  `notice/routine → 2`, `info/low → 3`, else 99); text falls
  back `text → data.text → data.summary → data.detail →
  compact k=v pairs of data's scalar fields` (truncated to 200
  chars; nested values skipped, not stringified). Non-dict rows
  are skipped.
- Deviation from the design doc, stated plainly: the doc's P1
  said the `_history`/`_events` renderers "already exist — they
  are just never fed". True for the section plumbing, not for
  the row shapes. Passing raw journal rows to the old `_history`
  printed `None: <result>` lines (journal rows have no
  `summary`/`name`); passing raw bus events to the old `_events`
  printed `[P?] <type>: ` lines with no text (bus events have
  `severity`/`data`, not `priority`/`text`). The renderers
  normalize both shapes instead of requiring every caller to
  adapt. No existing caller changes behaviour: the display
  shape still renders exactly as before (covered by tests).

`src/dfagent_harness/daemon.py` — `Daemon._record_snapshot`
passes `decisions=` (journal `recent_decisions(limit=3)`) and
`events=` (`list(self._recent_events)`) into `assemble()`.
Journal rows are newest-first; they are reversed to
chronological first, because `_history` renders the LAST two.
A journal fetch failure degrades to `None` (the old empty
sections), never to a dead tick. The snapshot is recorded
BEFORE `planner.tick` runs, so the decisions shown are the
previous ticks' — the cross-tick memory the model needs. The
planner's decision logic is untouched.

`src/dfagent_harness/server/routes_observe.py` — the
`GET /v1/snapshot` route passes the same two arguments from
`ctx.daemon` (journal + `_recent_events`, same reversal). It
assembles fresh, so it had to pass them itself — the daemon's
tick snapshot is not what the route serves. A missing journal
(before start) leaves the old empty sections, never a failed
route.

`tests/test_assembler.py` — new `TestHistoryAndEventsWiring`
(8 tests): journal-shaped decisions render with outcomes
(last two only); `ok`-flag-only rows render `ok`/`failed`;
display shape still works; empty input keeps the old
"no decisions recorded yet" / "nothing new" text; bus-shaped
events render P0-first with text from `data.text` and `k=v`
pairs for structured events; display shape still works;
malformed (non-dict) rows are skipped without crashing.

`tests/test_daemon.py` — new `RecordSnapshotHistoryEventsTests`
(2 tests): the tick snapshot passes chronological decisions +
bus events to `assemble()`; a journal failure passes `None`
for both and the tick still assembles.

`tests/test_server.py` — 2 new tests in
`TestSnapshotLoopWarnings`: the route passes chronological
decisions + bus events to `assemble()`; a daemon without a
journal serves the snapshot with both `None`.

## Offline proof

Targeted (worktree, main repo's `.venv` — the worktree has no
own venv; no live game involved):

```
.python -m pytest tests/test_m1_driver_helpers.py::TestCatalogCompleteness tests/test_assembler.py::TestHistoryAndEventsWiring tests/test_daemon.py::RecordSnapshotHistoryEventsTests tests/test_server.py::TestSnapshotLoopWarnings -q
18 passed in 4.11s
```

Full offline suite (exact AGENTS.md invocation, worktree,
main repo's `.venv` — the worktree has no own venv; no live
game involved), run 2026-11-30:

```
.python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
3319 passed, 2 skipped, 13 deselected, 660 subtests passed in 153.23s (0:02:33)
```

Ruff (`ruff check` on all 8 touched files — the repo has no
`[tool.ruff]` format config, so `ruff check` is the bar):
`All checks passed!`

Old-cap failure reproduced (same `_catalog` path, constant
patched back to 20000): omitted `link_lever`,
`manager_order_create`, `manager_order_remove`, `pull_lever`,
`queue_job`, `resume_job`, `set_farm_crop`, `suspend_job`.
New cap (32000): all 22 actions emitted, no `omitted_actions`.

## Live-proof bar (for the coordinator — NOT done by this track)

P3 — prompt carries `queue_job` / `set_farm_crop`:

1. On a live M1/driver run, read the run log's prompt record
   (the driver logs the full prompt per tick) and grep the
   `--- ACTION CATALOG ---` block for `"name":"queue_job"` and
   `"name":"set_farm_crop"`.
2. Confirm no `omitted_actions` key in that catalog block.
3. Negative control that the fix is live (not stale code): the
   catalog block must contain 22 actions; under the old cap it
   held 14.

P1 — snapshot carries decisions/events:

1. Let the daemon run at least 2 planner ticks (so the journal
   holds decisions), then `GET /v1/snapshot` and read the
   `sections.history` / `sections.events` fields (or the `text`):
   History must name a decision from a previous tick with its
   outcome (e.g. `queue brew x5: ok`), not "no decisions
   recorded yet"; Events must name a recent bus event with its
   P-level and text, not "nothing new".
2. Cross-check: the History lines must match the newest rows of
   the journal (`SELECT decision, ok, result FROM decisions
   ORDER BY id DESC LIMIT 3`) and the Events lines must match
   recent bus event types.
3. Negative control: on the first tick after a daemon restart
   (empty journal, no bus events yet) the sections read the old
   empty text — that is correct behaviour, not a regression.

Out of scope for live proof here: the decider, the flip to
`decider=llm`, and any claim about the model *using* the
history/events — this track only proves the information is in
the snapshot.

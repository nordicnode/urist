# INTEGRATION — diary nits: stocks-line duplication + ghost parents

Track: `track/diary-nits`, base `f2375ba`. Offline-only track: no live
game, daemon, DF, or Mikey's machine was touched. No merge, push, or
deploy — the coordinator gates the commit and does the live proof.

## What changed

### Bug 1 — stocks line duplicated (2x most entries, 3x in 129-07-18)

Root cause (traced, not guessed): there is exactly ONE code site that
appends the ledger line to a stored entry — `write_ai_entry`
(`src/dfagent_harness/diary.py`, the `body.rstrip() + "\n\n" + ledger`
append). The daemon write path (`daemon.py:2639`), the manual retry
route (`server/routes_journal.py:283`), and the rebuild
(`scripts/rebuild_diary.py`) each call it once per day, and
`_store_entry` replaces an entry for a date rather than appending to
it, so no code path accumulates ledger lines across rewrites. The
second (and third) copy is the MODEL echoing the prompt's `Ledger: ...`
part into its prose: the feed hands the model the ledger in copyable
machine-readable form (`diary_prompt`, `Ledger: Drink: 38 -> 35; ...`),
the model reproduces it, validation let it through, and the writer
appended the real one underneath. 3x in 07-18 is the same mechanism
with the model echoing the line twice in its prose.

Fix — one emission point, enforced, not a dedup filter:

- `src/dfagent_harness/diary.py:3029` — `_LEDGER_ITEM_RE`: one item
  of the machine-readable ledger line (`Drink: 38`, `Citizens: 7`,
  including the old `Souls:` label).
- `src/dfagent_harness/diary.py:3691` — `_ledger_echo(body)`: returns
  the first ledger-formatted item in a model's entry, else None.
  Non-string input returns None (pure text check, never raises).
- `src/dfagent_harness/diary.py:3733` — `_validate_ai_entry` now
  rejects an entry that restates the ledger line, with a correction
  naming the problem ("the ledger is appended by the writer, not
  written in the prose — mention a stock only in a sentence about a
  change, with the numbers as words"). A rejected entry is retried
  with that correction (existing retry loop, max 3 attempts); a
  model that keeps echoing skips the day, never storing a doubled
  line.

Prose without the colon form is untouched: "Drink fell from
thirty-eight to thirty-five" and "Drink 38" never match — the
number checks own those. The template renderer is untouched (it
emits the ledger once, and is retired from the write path anyway).

Considered and NOT done: removing the `Ledger:` part from the prompt
would not deterministically stop the echo (the model could still
write `Drink: 35 -> 33` from word-form facts) and would take away the
numbers the dated stock-change sentences need. Stripping a ledger
line out of stored text post-hoc would be the banned dedup filter.
The validator rejection is the same mechanism the codebase already
uses for debris, list-prose, and wrong numbers.

### Bug 2 — ghost parents (Catten Tiristkol / Solon Bimlegon as Logem's parents)

Root cause (traced in code): the Lua relations reader
(`src/dfagent_harness/lua/json.lua`, `dfh_relations`) merges TWO
sources into one list, with no conflict resolution for single-valued
roles:

1. `unit.relationship_ids` slots (Mother, Father, Spouse, Lover, Pet)
   — one person per role, recorded with `strength = nil`.
2. `historical_figure.histfig_links` — subtype-derived types, recorded
   with `strength = link_strength`.

The link types include `histfig_hf_link_motherst` / `fatherst` /
`spousest` / `loverst` (confirmed present in the installed DFHack
0.47.05-r8 `third_party/df_47_05/hack/symbols.xml`), which derive to
the same type strings (`mother`, `father`, `spouse`, `lover`) as the
slots. The dedup in `add()` is by `type + histfig_id`, so a link to a
different person under the same type is kept alongside the slot. For
Logem that yields two mothers (Okuuxen + Catten Tiristkol) and two
fathers (Etur Ikudsibrek + Solon Bimlegon), and `diary_prompt` renders
every relation as "close to {type} {name}", so the 129-08-01 entry
named all four as his parents.

The rule (derived from the code, not from `in_fort`): **for a
single-valued family role (mother, father, spouse, lover, pet), the
relationship_ids slot is the parentage record; a same-type entry
carrying a strength is histfig-link-derived and is not family.**
`in_fort` is NOT the discriminator — a real parent can be in the fort
(a fort-born child's parents are), and a link-derived one can be
outside it. The discriminator is the source, and the source is
recorded in the data as the presence of `strength`: the Lua docstring
itself says "strength (histfig link strength, nil for family)".

Fix — at the record builder, so every consumer (diary feed and the
snapshot citizen section, both of which read `dwarf_record`) gets
real parents only, for recorded samples old and new:

- `src/dfagent_harness/dwarves.py:223` — `_SINGLE_VALUED_FAMILY`:
  `{"mother", "father", "spouse", "lover", "pet"}`. (`pet` has no
  colliding 0.47.05 link subtype — `pet_ownerst` derives to
  `pet_owner` — so it is defensive only.)
- `src/dfagent_harness/dwarves.py:227` —
  `_is_link_family_relation(rel)`: true when the type is a
  single-valued family role AND `strength is not None`.
- `src/dfagent_harness/dwarves.py:242` — `_real_relations(relations)`:
  the relations list with link-derived single-valued family entries
  removed. Multi-valued relations (deity, child, companion, ...)
  always come from the links and are kept, strength and all.
- `src/dfagent_harness/dwarves.py:588-590` — `diff_unit_samples`
  compares relations over `_real_relations` only, so a ghost parent
  appearing in the current sample is not "gained a mother", and a
  dropped ghost is not a "lost" one. A real parent gained is still
  reported.
- `src/dfagent_harness/dwarves.py:671,673` — `dwarf_record` filters
  both the record's relations and the `prev_relations` used for the
  `new_today` marking.

Deliberately NOT changed: the Lua reader still records both sources
into the Store. The record builder is where bad game data is already
corrected (cf. the LP-8 minor-mood strip in the same function), and a
Lua change would need live verification plus a redeploy while leaving
already-recorded samples unclean — the Python filter fixes the feed
for all samples. A future Lua cleanup could stop emitting
link-derived family entries, but it is not needed for this fix.
Also untouched: `build_diary_feed`'s `related`-states loop
(`diary.py:1946`), which still iterates the raw relations — inert
after the fix, since `related_states` is only consulted for relations
present in the record.

Judgement call, stated plainly: when the slots are empty for a role
but a link entry exists, the link entry is dropped too — the links
are not parentage evidence, and the diary's grounding rule prefers
omission over a possibly-false parent. If the live check below shows
the link entries are ever the ONLY record of a real parent, that call
needs revisiting.

## Offline proof

New tests (all in the worktree, all passing):

- `tests/test_diary.py::TestValidateAiEntry` — ledger echo rejected
  (full line, single item, lowercase, old `Souls:` label); prose
  stock sentences without the colon form pass; malformed-input table
  for `_ledger_echo` (None, int, list, empty, no-colon prose).
- `tests/test_diary_feed.py::TestAIWriter` — echo → reject → retry →
  stored entry has `Drink:` exactly once; persistent echo → raises
  after 3 attempts, nothing stored; rewind-rewrite (same date written
  twice) stores the ledger once; two days store one ledger line each.
- `tests/test_diary_feed.py::TestGhostParents` — Logem's record keeps
  only Okuuxen + Etur (deity kept); a real in-fort parent is kept
  while a link-derived out-of-fort father is dropped; slot spouse
  kept, link spouse dropped; diff ignores a ghost parent appearing
  but still reports a real parent gained; feed-level prompt names
  only Okuuxen + Etur; malformed-input table for
  `_is_link_family_relation` / `_real_relations`.

Targeted: `29 passed, 26 subtests passed`.

Full offline suite (exact AGENTS.md invocation, in the worktree,
main checkout's venv since worktrees carry no `.venv`):

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
3319 passed, 2 skipped, 13 deselected, 686 subtests passed in 152.20s
```

Ruff (`ruff check`, the project's gate — `ruff.toml` selects F rules
only; the project never adopted `ruff format`, and the base files are
already not format-clean, so `format --check` deviations are
pre-existing, not from this change):

```
ruff check src/dfagent_harness/diary.py src/dfagent_harness/dwarves.py tests/test_diary.py tests/test_diary_feed.py
All checks passed!
```

Pre-push self-review (as critic, 2026-11-30): no findings. Checked:
every function touching untrusted input validates types
(`_ledger_echo` guards non-str, `_is_link_family_relation` /
`_real_relations` guard non-dict / non-list); error paths end the
right thing (validation rejection → retry → skip after 3, never a
stored bad entry); no duplicated blocks; no stale comments/docs;
no new public endpoint. One note: `dwarf_record` still copies
`strength` through for kept (multi-valued) relations — intended, the
field is part of the record for deity/child links.

## Assumption the coordinator must verify live (parents)

The strength discriminator is derived from the Lua code, but the
live Store rows were NOT inspected (offline-only track). Before
relying on the fix, run one query against the live Store
(`world.db`, Logem unit 5073, latest sample at or before
129-08-01) and confirm the four parent entries split exactly as
the code predicts:

- mother Okuuxen, father Etur Ikudsibrek: NO `strength` key (slot).
- mother Catten Tiristkol, father Solon Bimlegon: `strength` is an
  integer (link).

If the split is reversed (Okuuxen/Etur carry a strength and
Catten/Solon do not), the rule is backwards and this fix must NOT
be deployed — report that back and the rule gets re-derived from
the actual rows. If any of the four entries has an unreadable
strength (None on a link entry), that ghost slips through the
filter (fail-open) and needs a Lua-side look.

## LIVE-PROOF BAR (for the coordinator)

Do NOT close either nit on the offline suite alone. Both need a
fresh diary write on the live fort with this code deployed.

Stocks (any next AI-written day, e.g. the next day-boundary write
after deploy):
1. The new entry's body contains the machine-readable stocks line
   exactly once — `grep -c` the `Drink:` line in that entry's body
   is 1 (count the `Drink: N` occurrences, not sentences about
   drink in words).
2. The entry was written in at most 3 model attempts (a rejection +
   retry is expected if the model echoes; a skipped day with a
   `diary_error` naming the ledger echo is also a pass of the
   guard, but not of the entry — the bar is a STORED entry with
   one ledger line).
3. Rewind-rewrite check (only if a rewind happens anyway — do not
   force one for this): an entry rewritten for the same date still
   carries the line once.

Parents (rebuild 129-08-01 with `--dates 129-08-01`, or the next
day whose feed carries Logem — the bar is the same either way):
1. The rebuilt entry's prompt (dump via `dump_diary_prompt.py` or
   the feed check) lists Logem's relations as mother Okuuxen and
   father Etur Ikudsibrek ONLY — no Catten Tiristkol, no Solon
   Bimlegon anywhere in the prompt.
2. The rebuilt entry names no ghost parent: `Catten` and `Solon`
   do not appear as Logem's parents in the entry text.
3. The entry still names a real parent where the day gives reason
   to (or, if the day has no parent occasion, at minimum the feed
   check in (1) passes — the feed is the fix's output; the entry
   is the model's choice of what to use).

Also re-check the 129-07-24 rebuilt entry (VG-41's bar item) still
reads as before — this change must not alter its stocks line or its
dwarf-focus content beyond the single ledger line.

# VG-38 — diary validator: wound COUNT vs wounded-DWARF count

## What changed

- `src/dfagent_harness/diary.py`
  - `_group_counts` (~line 1345): the `wounded` group dict now also
    carries `wound_total` — the sum of the per-dwarf wound counts
    (`r["wounds"]`, the same numbers the prompt shows per dwarf, e.g.
    "Logem: 2 wounds"). The wounded `count` is still wounded
    citizens.
  - New constant `_WOUND_NOUN_WORDS` (~line 3048): wound words that
    name injury instances (`wound(s)`, `wounding`, `injur(y|ies)`,
    `injuring`, `mark(s)`, `cuts`, `bruise(s)`) as opposed to dwarf
    states (`wounded`, `injured`, `hurt`, `cut`, `bruised`). Bare
    `cut` is deliberately NOT in the set: it is the adjective
    ("two cut dwarves" carries its noun, so the dwarf-noun rule
    still catches it); `cuts` is unambiguously the noun.
  - `_check_group_claims`, bare-count loop (~line 3312): for the
    `wounded` key only, a number is a wounded-dwarf claim only when
    a dwarf noun or a linking verb joins it to the condition
    ("two wounded dwarves", "two dwarves are wounded"), or when the
    word itself is a dwarf state ("six wounded"). A bare instance
    noun ("two wounds", "three cuts", "carrying two wounds") — or a
    participle modifying one ("two cutting wounds") — is an injury
    count: checked against the feed's `wound_total` when the feed
    carries one, skipped when it does not (no ground truth, no
    guess). The apiece/each guard still runs first, so "one wound
    apiece" is never read as a total.
- `tests/test_diary_feed.py`
  - New class `TestWoundCountVsWoundedDwarves` (7 tests, 11
    subtests): the VG-38 table plus `_group_counts` coverage.

No other files changed. No prompt change: the model already sees
the per-dwarf wound counts on each dwarf's line; the validator now
checks injury counts against the same ground truth. `dfkit`
untouched.

## Root cause

The "wounded" group keyword matches the injury noun itself
(`wound(s|ed|ing)?`, `injur(y|ies|ed|ing)?`, `marks?`, `hurt`,
`cut`, `bruis...`), the dwarf noun in the bare-count pattern is
optional, and the feed count is wounded citizens. So "two wounds"
on the single citizen matched as a claim of 2 wounded dwarves vs
the feed's 1 of 1 and raised `ValueError`. Logem (sole citizen)
carries 2–3 wounds, so any entry mentioning the wound count could
never pass while he carries 2+ wounds — proven live 2026-11-30
(daemon_events 6873/6877/6881: "claims 2 wounded but the feed says
1 of 1 are" twice, "claims 3 wounded" once). Consequence: the diary
wrote NO entry for any re-reached day, and LP-24's positive half
(one clean entry on a re-reached day) was BLOCKED by this, not by
the model or the key.

## Fix direction

Both preferred directions, (a) and (b):

- (a) The validator distinguishes an injury count from a
  wounded-dwarf count, as above.
- (b) Feed-side: `_group_counts` supplies `wound_total`, so "two
  wounds" is validated against the true wound total instead of
  dropped silently. A wrong injury count still fails ("three
  wounds" vs total 2 raises).

No deviation from the preferred direction. The check was NOT
weakened to skip wound numbers: a wrong dwarf count ("two wounded
dwarves" when only one is wounded) still fails, and a wrong injury
count fails against `wound_total`.

Preserved guards, all still passing: the partitive guard ("six of
the seven" — the seven is the total, never a claim), the
apiece/each per-dwarf guard ("one wound apiece"), and the bare-zero
check (untouched — "no wounds" when citizens are wounded is still
rejected; it is not part of this bug since count > 0 implies
wounds exist). The 04-01/04-05 probe cases in the comments keep
passing: "six wounded" is still a dwarf claim (state form),
"six of the dwarves wounded" and "six of my seven dwarves are
carrying wounds" still check as dwarf claims, and the exact 04-05
entry is still rejected (its "every soul ... carrying exactly one
mark" fires the all-pattern; its wound numbers are wrong too).

One deliberate scoping note: feeds whose group counts come from
`apply_snapshot_counts` (rebuild-only) carry no `wound_total` —
snapshots record wounded citizens, not wound totals — so on those
feeds a bare injury count is skipped, never guessed. That matches
the validator's standing rule (silence where there are no facts).

## Test table and results

Feed for the table: Logem, sole citizen, 1 of 1 wounded,
`wound_total` 2 (or 3 where noted). All via
`diary._validate_ai_entry`.

Must PASS validation — all pass:

| Entry | Why it passes |
|---|---|
| "two wounds" | injury count 2 == wound_total 2 |
| "three wounds" (total 3) | injury count 3 == wound_total 3 |
| "carrying two wounds" | injury count, no dwarf noun/verb |
| "one dwarf with three cuts" (total 3) | "three cuts" is an injury count |
| "two wounds on the only dwarf" | injury count; "only dwarf" is not a claim |
| "two cutting wounds" | participle modifying a wound noun |
| "six wounds between them" (6 of 7, total 6) | injury count 6 == total 6 |
| "one wound apiece" (total 2) | apiece guard: per-dwarf, not a total |
| "seven wounds" with NO wound_total in feed | skipped: no ground truth, no guess |

Must FAIL validation — all fail:

| Entry | Why it fails |
|---|---|
| "two wounded dwarves" (1 of 1) | dwarf claim 2 != 1 |
| "two dwarves are wounded" (1 of 1) | dwarf claim 2 != 1 (noun + verb) |
| "three souls are hurt" (1 of 1) | dwarf claim 3 != 1 (noun + verb) |
| "six wounded" (1 of 1) | state form is still a dwarf claim |
| "three wounds" (total 2) | wrong injury count vs wound_total |
| "two wounds" (total 3) | wrong injury count vs wound_total |

Also: `test_group_counts_carries_wound_total` — one dwarf with 2
wounds gives count 1 / total 1 / wound_total 2; three dwarves
with 2/1/0 wounds give count 2 / total 3 / wound_total 3.

## Offline suite result

Exact invocation from the task (repo `.venv`, read-only):

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not \
  TestDiagnoseLive and not TestSitesLive and not TestTasksLive and \
  not TestWikiLive"
```

Result: **3154 passed, 2 skipped, 13 deselected, 560 subtests
passed** in 146.27s.

## Ruff result

`ruff check` (the project's enforced gate; `ruff.toml` selects
Pyflakes F rules only, CI runs `ruff check` and nothing more):
**All checks passed!** on both changed files. Note: `ruff format
--check` reports both files would be reformatted — that is
pre-existing (both files fail it at base HEAD too); the project
never adopted `ruff format`, so it is not part of the gate.

## Live-proof bar for the coordinator

With Logem carrying 2+ wounds, run the diary path for a
re-reached day and confirm:

1. An entry that mentions the wound count (e.g. "two wounds")
   passes validation and is written — the exact failure from
   daemon_events 6873/6877/6881 no longer occurs.
2. The written entry is clean under both diary bars
   (validator pass PLUS the independent re-check: dwarf-focus,
   events-not-stats).
3. This also closes LP-24's positive half (one clean entry on a
   re-reached day) if the entry is clean.

Negative live check worth one line in the log: an entry claiming
"two wounded dwarves" while only Logem is wounded must still be
rejected — the fix distinguishes the claim, it does not weaken it.

## Open questions

None. The one judgment call worth flagging: bare `cut` is treated
as a dwarf state, not an injury noun ("two cut" alone is read as
two cut dwarves). That preserves the old behaviour for that
phrasing; the realistic forms ("two cuts", "two cut dwarves",
"two cut wounds") are all classified correctly.

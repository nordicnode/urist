# PROOF — lp21-shared-helper: one canonical insane check, seven copies deleted

Branch: `track/lp21-shared-helper`, base `origin/main` (0fa60a5).
Worktree:
`/home/hatch/workspace/df-agent-harness-worktrees/lp21-shared-helper`.
Do NOT merge — coordinator gates and merges. Deploy waits for wake
(Python-only change; no Lua touched).

No rebase done (coordinator's call): `origin/main` has since moved
— the insane-idle-holders track merged as 53b7ec7 while this track
ran. That merge touches `idle.py` only (9 lines in `_holders`,
plus `tests/test_idle.py` and its proof files); this track's
idle.py change is the top-of-file import plus the deleted
`_INSANE_MOOD_*` block and `_is_insane` def — different hunks,
so the merge should be clean.

## The audit — the seven copies, verified before unifying

LP-21: mood 5/6/7 = Melancholy/Raving/Berserk; an insane dwarf
takes no orders. The rule existed as a separate copy in seven
modules. Each was read in full before unifying; the table is
what the code actually said, not what the comments claimed.

| Module | Local name | Non-dict citizen | Bool mood id | Name match |
|---|---|---|---|---|
| `idle.py:145` | `_is_insane` | **RAISES AttributeError** (`citizen.get`) | excluded (`_is_int`) | exact title-case str |
| `planner.py:1199` | `_is_mood_insane` | False | excluded | `in` (non-str reads False) |
| `slab.py:151` | `_is_insane` | False | excluded | exact title-case str |
| `stress.py:201` | `_is_insane` | **RAISES AttributeError** | excluded (`_is_int`) | exact title-case str |
| `stress_relief.py:195` | `_is_insane` | False | excluded (`_is_int`) | exact title-case str |
| `suspended_job.py:587` | `_is_mood_insane` | False | excluded | `in` (non-str reads False) |
| `ui.py:483` | `_is_insane` | False | excluded | exact title-case str |

Shared semantics (all seven, on dict inputs): mood int in
{5, 6, 7} (bool excluded) OR mood_name an exact title-case
"Melancholy"/"Raving"/"Berserk" string; anything missing or
malformed reads sane — fail open, never raises on a dict.

**The one difference:** `idle._is_insane` and `stress._is_insane`
had no non-dict guard and raised `AttributeError` on a
non-dict citizen; the other five returned False. The canonical
helper takes the five-copy behaviour (False). This is the ONLY
semantic difference found, and it is strictly safer: no live
caller passes a non-dict (every call site guards with
`isinstance(citizen, dict)` or iterates a citizens list of
dicts — the live proof's `predicates_live` rows are identical
before/after on every live citizen), and the live verifier
probes it directly (`predicates_non_dict`: before-phase
idle/stress RAISED, after-phase all False).

**The moods.py trap, found while auditing:** `moods.py` already
held `_INSANE_MOOD_IDS` / `_INSANE_MOOD_NAMES` — but its NAMES
set is LOWERCASE (`{"melancholy", "raving", "berserk"}`), matched
case-insensitively (and strip-tolerantly) by `detect_moods`.
The seven copies all match exact title-case. A canonical helper
built on the lowercase set would have CHANGED behaviour (a
lowercase `"raving"` would newly count as insane). So the
canonical constants are title-case (`INSANE_MOOD_NAMES`), and
the lowercase set is renamed `_INSANE_MOOD_NAMES_LOWER` and
kept for `detect_moods` only.

## The migration

Canonical home: `moods.py` (pure logic, no harness imports —
verified: it imports only `typing`).

- `moods.INSANE_MOOD_ID_TO_NAME = {5: "Melancholy", 6: "Raving",
  7: "Berserk"}` — the single literal source.
- `moods.INSANE_MOOD_IDS = frozenset(...)` of its keys,
  `moods.INSANE_MOOD_NAMES = frozenset(...)` of its values.
- `moods._INSANE_MOOD_IDS` kept as an alias of
  `INSANE_MOOD_IDS` (back-compat; `detect_moods` uses it).
- `moods.is_insane(citizen)` — the canonical boolean helper
  (shared semantics above, non-dict reads False).
- `moods.insane_mood_name(citizen)` — the label form
  ('Melancholy'/'Raving'/'Berserk' or None), id-first order,
  matching `actions._insane_mood_name` exactly.

| Module | What changed | Local name now |
|---|---|---|
| `idle.py` | sets + `_is_insane` deleted | `from .moods import is_insane as _is_insane` |
| `planner.py` | sets + `_is_mood_insane` deleted; `_insane_mood_label` keeps its body, reads the canonical constants | `from .moods import is_insane as _is_mood_insane` |
| `slab.py` | sets + `_is_insane` deleted | `from .moods import is_insane as _is_insane` |
| `stress.py` | sets + `_is_insane` deleted; `dig_block_reason` reads `INSANE_MOOD_NAMES` / `INSANE_MOOD_ID_TO_NAME` (its inline `{5: ...}` mapping is gone) | `from .moods import is_insane as _is_insane` |
| `stress_relief.py` | sets + `_is_insane` deleted | `from .moods import is_insane as _is_insane` |
| `suspended_job.py` | sets + `_is_mood_insane` deleted | `from .moods import is_insane as _is_mood_insane` |
| `ui.py` | sets + `_INSANE_MOOD_LABELS` + `_is_insane` deleted; `_insane_label` keeps its body, reads the canonical constants | `from .moods import is_insane as _is_insane` |
| `survival.py` | all 7 deferred `from .planner import _is_mood_insane` sites deleted; one top-level import (moods imports nothing from the harness, so the planner cycle that forced the deferral is gone) | `from .moods import is_insane as _is_mood_insane` (top-level) |
| `daemon.py` | the one local `from .planner import _is_mood_insane` retargeted | `from .moods import is_insane as _is_mood_insane` |
| `actions.py` | `_INSANE_MOOD_ID_TO_NAME` / `_INSANE_MOOD_NAMES` are now aliases of the canonical constants; `_insane_mood_name` is the canonical function itself (direct alias, so the identity test holds); `_INSANE_MOODS` still derived from the mapping's keys | `from .moods import INSANE_MOOD_ID_TO_NAME, INSANE_MOOD_NAMES, insane_mood_name` |
| `affordances.py` | `_INSANE_MOODS` now `tuple(INSANE_MOOD_IDS)` | `from .moods import INSANE_MOOD_IDS` |
| `moods.py` | canonical home (above); `detect_moods` inline check untouched except the renamed lowercase set | — |
| `store.py` | comments only (planner references → moods) | — |

### What stays copied, and why

- **`store._insane_mood_name` + its lowercase sets** — NOT
  migrated. Its convention is deliberately different: it
  lowercases its output for the diagnosis strings ("died of
  thirst while insane (raving; ...)") and matches `mood_name`
  case-insensitively ("the collect's spelling varies in
  case"). Migrating it to the exact title-case rule would
  change diagnosis text and drop lowercase/case-variant
  matches. Values identical (ids {5,6,7}); convention
  different on purpose.
- **`moods.detect_moods` inline insane check** — NOT migrated
  to `is_insane`. Same reason in the other direction: it
  matches `mood_name.strip().lower()` against the lowercase
  set, so a lowercase or padded `"raving"` excludes the dwarf
  from the strange-mood list; `is_insane` would not match it.
  The two rules answer different questions (mood detection vs
  the LP-21 able check) and their case handling differs
  deliberately.
- **`affordances._own_labor_block` int-only check
  (`affordances.py:743`) and `actions._construction_labor_holders`
  int-only check (`actions.py:4150`)** — NOT widened to
  `is_insane`. Both read the mood INT only, mirroring the
  build fail-fast's int read; widening to also read
  `mood_name` would exclude dwarves the gate currently passes
  (a record with a Raving name but a missing/unreadable int).
  Behaviour-unchanged forbids it. Only the constant migrated.
- **Label order: `planner._insane_mood_label` and
  `ui._insane_label` stay name-first; `moods.insane_mood_name`
  (and `actions._insane_mood_name`) are id-first.** On a record
  whose mood id and mood_name disagree (e.g. mood 5 +
  "Raving"), the two orders name different moods. The collect
  never produces such a record (both labels come from one
  `df.mood_type`), so this is unobservable on live data — but
  unifying the order would still be a behaviour change on
  inconsistent input, so each label keeps its original order.
  The pre-existing inconsistency is recorded here, not fixed.
- **`ui._insane_label` still raises on a non-dict citizen**
  (no guard added — its old body had none, and it is only
  called after `_is_insane` passes on a dict). Kept exactly.

### What is gone

No module outside `moods.py` (and the deliberate `store.py`
copy) now holds an insane-mood literal: `grep
_INSANE_MOOD_IDS\|_INSANE_MOOD_NAMES` over `src/` returns only
`moods.py` (canonical + lowercase `detect_moods` set +
back-compat alias), `store.py` (deliberate lowercase copy),
and `actions.py` (aliases of the canonical constants).
Twelve files referenced the rule before this track
(coordinator's grep); after it, the boolean check has one
home and the only remaining second copy is `store.py`'s
lowercase reader, recorded above.

## Live proof — scratch forts, real insane dwarves

Stack: Xvfb :119, DF RPC 5019, daemon HTTP 8804, DF dir
`scratch/lp21-shared-helper/df`, daemon state dir
`scratch/lp21-shared-helper/state`. Neighbouring stacks left
untouched (:116/5016 DF 2431, :118/5018 DF 48547). Live S2
daemon/fort and the year-run-336 stack (both on Mikey's asleep
machine) never touched. The game stayed paused throughout
every run; 0 decisions were executed (decide() was called
in-process on live snapshots).

Starter: `scratch/lp21-shared-helper/start_scratch.py` (the
insane-holder-counts starter, renamed + re-ported);
verifier: `scratch/lp21-shared-helper/verify_shared_helper.py`
(`--phase before|after --fort 129|gen2|clean`). Before-phase
runs import the main repo `src` (origin/main 0fa60a5, this
track's base); after-phase runs import the worktree `src`; the
daemon only serves snapshots (loop paused), so the before/after
difference is exactly the changed pure functions. Each phase
re-collects fresh, so the two runs see the same fort state
(paused — the fort does not advance between runs).

### Fort 1: region2-00125-04-12-00129-07-03 (Logem)

Live on load: **Logem Uzolònul, id 5073, mood 6, mood_name
"Raving", stress level 100000/category 0, labors [BREWER,
HERBALIST, MINE, PLANT], idle, sole living citizen**, drink 25,
food 325, stone 0, 11 ghosts. Workshops: Carpenters 1, Still 1.

| Check | BEFORE | AFTER |
|---|---|---|
| Predicates on Logem (all 9: moods/idle/planner/slab/stress/stress_relief/suspended_job/ui/survival) | all True | all True — identical |
| Predicates on a non-dict citizen (None / "Logem" / 6) | idle, stress **RAISED AttributeError**; rest False | all False (the one recorded difference — see audit) |
| VG-49 fixture (Raving, cat 2, level 50000) | all 9 predicates True; `actions` name "Raving"; dig_allowed False, reason names Raving; with a sane cat-2 miner added, True | identical |
| Site 1 live: `dig_allowed` / `dig_block_reason` on Logem (MINE holder) | False / names Raving | identical |
| Site 2 live counts (all / sane) | HERBALIST/PLANT/BREWER/MINE all `[5073]`, sane `[]` | identical |
| Site 3 + relief + idle: slab MASON/DETAIL, relief COOK/MASON, `idle_hands_step`, `craft_step`, `cook_step` | all False / None | identical |
| `survival.dying_citizens` | `[{5073 Logem, thirst 60199, hunger 89911, insane True}]` | identical |
| `moods.detect_moods` | `[]` (insane excluded) | identical |
| `decide()` on the live snapshot (ghost + workshop site; with and without a dig site) | 6 decisions each, identical lists | **byte-identical** — same 6 decisions, same reasons, same kwargs |
| `slab_step_live` on the real snapshot (ghost Lòr) | None — stone 0 gates the chain first | identical |

The full decide() lists are in
`scratch/lp21-shared-helper/verify-129-before.jsonl` and
`verify-129-after.jsonl` (`decide_live_no_dig_site`,
`decide_live_dig_site` rows); the automated diff over the two
files reports every step IDENTICAL except `baseline`
(`predicate_notes`: the before tree lacks
`moods.is_insane`/`survival._is_mood_insane` as module
attributes — expected) and `predicates_non_dict` (the recorded
idle/stress raise → False change).

### Fort 2: gen2-region7-00332-0-00334-05-23 (Fikod)

Live on load: **25 citizens, drink 98, food 88, stone 0;
Fikod Mistêmseng, id 4070, mood 6, mood_name "Raving",
stress 54111/category 0, profession Miller, idle** — the only
insane citizen. Workshops: Still 2, Kitchen 1, Carpenters 2,
Craftsdwarfs 1. Fikod holds no counted labor (MILLER + hauling
only), so every holder count reads all == sane on this fort.
`detect_moods` also reads 4 Dwarven Babies (mood 8, mood_name
"Baby") — mood 8 is not insane, and the before/after rows agree
on that too.

| Check | BEFORE | AFTER |
|---|---|---|
| Predicates on all 25 live citizens (all 9) | Fikod True on all 9, everyone else False | identical |
| Predicates on a non-dict citizen | idle, stress RAISED AttributeError; rest False | all False (the one recorded difference) |
| VG-49 fixture | all 9 True; dig_allowed False, reason names Raving; with a sane cat-2 miner added, True | identical |
| Site 1 live: `dig_allowed` (miners 13521, 13522, 12518) | True, reason None | identical |
| Site 2 live counts | all == sane on every labor (HERBALIST 9 holders, PLANT 2, BREWER 2, COOK 1, MINE 3, WEAVER/CLOTHESMAKER 1, FORGE none) | identical |
| Site 3 + relief + idle: slab MASON/DETAIL True (sane holders); relief COOK/MASON True; `idle_hands_step` None; `craft_step` "enable WOOD_CRAFT on Udib Kinrigòth" (13521, sane); `cook_step` "cook a meal (meal relief)" (PrepareMeal x2) | as listed | identical |
| `survival.dying_citizens` | `[{4070 Fikod, thirst 59605, hunger 87469, insane True}]` | identical |
| `decide()` on the live snapshot | 7 decisions (8 with a dig site), incl. the WOOD_CRAFT relief toggle on sane Udib Kinrigòth (13521); no toggle names Fikod | **byte-identical** — same 7/8 decisions |
| `slab_step_live` (ghost Lòr — the 129 ghost name, passed identically in both phases; gen2's own ghosts were not enumerated) | None — stone 0 gates the chain first | identical |

The automated diff over `verify-gen2-before.jsonl` vs
`verify-gen2-after.jsonl` reports every step IDENTICAL except
`baseline` (`predicate_notes`, as on 129) and
`predicates_non_dict` (idle/stress raise → False, as on 129).

### Sane control: clean base region2-00125-04-01

Live: **7 citizens, all sane (mood -1/none), drink 38, food
32, stone 0**. Workshops: Carpenters 1.

| Check | BEFORE | AFTER |
|---|---|---|
| Predicates on all 7 live citizens | all False on all 9 | identical |
| Predicates on a non-dict citizen | idle, stress RAISED; rest False | all False (the one recorded difference) |
| VG-49 fixture | all 9 True; dig_allowed False, Raving reason | identical |
| Site 1 live: `dig_allowed` (miner 5407) | True | identical |
| Site 2 live counts | all == sane on every labor | identical |
| Site 3 + relief + idle | slab/relief reads as logged | identical |
| `decide()` on the live snapshot | 3 decisions; with a dig site, 5 incl. "enable MINE on Rakust Cattenaval" (want 2, only 5407 holds) | **byte-identical** — same 3/5 decisions |

The automated diff over `verify-clean-before.jsonl` vs
`verify-clean-after.jsonl` reports every step IDENTICAL except
`baseline` (`predicate_notes`) and `predicates_non_dict`, as
on both other forts.

### Recording notes (honest)

- The first gen2 probe collect (a bare `collect()` call
  outside the verifier) came back without the `units` section
  (keys: buildings, burrows, caravans, errors, items, jobs,
  justice, kitchen, map, meta, reports, status, stocks) — the
  same collect flakiness the holder-counts track saw on 129.
  The verifier retries the collect up to 3 times when a
  section is missing; all evidence above is from complete
  collects (status date + citizens present). The flakiness is
  in `observe.collect` on these forts under load, not in the
  changed code (observe.py is untouched by this track).
- The gen2 `decide()` rows name the ghost "Lòr Mebzuthkin"
  because the verifier passes that ghost name on every fort
  (the 129 default); both phases pass the same name, so the
  before/after comparison is valid, but the gen2 slab rows do
  not exercise a gen2 ghost. The slab chain is gated by stone
  0 on all three forts anyway (`slab_step_live` None in both
  phases everywhere); the slab read that IS exercised is
  `_has_labor`, identical before/after on all three forts.
- The before-phase `moods.is_insane` / `survival._is_mood_insane`
  rows are planner-reference values (see the verifier header):
  the before tree has no `moods.is_insane` and binds
  survival's check only inside functions. The comparison is
  per-predicate values on identical inputs, which is what
  behaviour-unchanged means here.

## Verification

- Offline suite (exact AGENTS.md invocation): **7622 passed,
  2 skipped, 13 deselected, 1700 subtests passed** (393.78 s).
  (Base at the holder-counts track: 7538 passed — the +84 are
  the new canonical-helper / identity tests.)
- `ruff check` clean on all 13 touched `src/` files + all 4
  touched test files.
- New tests (in `tests/test_moods.py`): `TestIsInsane` (6:
  ids, names, exact-title-case-only, malformed reads sane,
  non-dict reads sane, id/name disagree still insane),
  `TestInsaneMoodName` (4: id names, name-only, id-wins,
  sane/unreadable are None), `TestCanonicalIdentity` (4:
  constants, all seven aliases ARE `moods.is_insane`,
  survival uses it, actions label reader IS canonical).
  Replaced VG-49 drift tests with import-identity tests in
  `test_lp13_slab.py` (2), `test_lp26_stress_relief.py` (1),
  `test_suspended_job.py` (1). `test_lp21_fix.py` (planner
  `_is_mood_insane` behaviour table) passes unchanged through
  the alias.
- Pre-push self-review: SELF-REVIEW.md in this directory
  (the root SELF-REVIEW.md was not touched).

## Teardown verification

`teardown_scratch.py teardown --stack
scratch/lp21-shared-helper/stack.json` exit 0 on each of the
three lifecycles, final `check` exit 0 — all PIDs gone, ports
5019/8804 free, :119 socket gone. Lifecycle PIDs: 129 daemon
58455 / DF 56502 / Xvfb 56476; gen2 daemon 64300 / DF 62780 /
Xvfb 62767; clean daemon 68450 / DF 68150 / Xvfb 68137.
Neighbouring stacks left running untouched (:116/5016 DF 2431,
:118/5018 DF 48547).

## Open items / notes for the coordinator

* **Expected merge points with origin/main:** the
  insane-idle-holders merge (53b7ec7) touches `idle.py`
  `_holders` (different hunk from this track's top-of-file
  import + deleted block) and `tests/test_idle.py` (untouched
  here); the insane-dig-allowed merge (e436ff1) touches
  `tests/test_stress.py` only (untouched here). A dry-run
  `git merge-tree` of this branch tip against current
  `origin/main` reports 0 conflict markers. No rebase done —
  merge is the coordinator's call.
* Deploy waits for wake, per the brief (Python-only change;
  no Lua touched).
* No keystrokes, no dialog changes, no live deploys, no
  spending, nothing sent/posted as Mikey, no deletions.

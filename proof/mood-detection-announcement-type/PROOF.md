# PROOF — mood-detection-announcement-type (gap R3-P2-10)

## Verdict: TYPED (switched, live-proved)

The mood/insanity detector `moods.assess_mood_outcome` now reads
`announcement_type` first, with the text phrases as fallback only.
A type DOES cover the insanity cases — so this is a switch, not a
negative.

## What was already done on main (verified, not redone)

- `src/dfagent_harness/lua/reports.lua` already carries
  `announcement_type` per entry (resolved from `df.report.type`
  through `df.announcement_type`), verified on current main
  (branch base `origin/main` 545e803).
- `src/dfagent_harness/day_events.py` already maps it
  (`report_kind(text, announcement_type)`, type-first).

The remaining half — `moods.py` ~288–291, `INSANITY_PHRASES`
substring matching in `assess_mood_outcome` — is what this track
changed. Scope check: `INSANITY_PHRASES` is used in exactly one
place (`assess_mood_outcome`'s `notes_text` branch); no production
code calls `assess_mood_outcome` today (tests + docs only), but it
is the documented mood-outcome assessor (R2-17), so the switch
lands there. The other live insanity signals (mood ids 5/6/7 via
`detect_moods`, `stress._is_insane`, `idle._is_insane`,
planner `_is_mood_insane`) already read the typed `unit.mood`,
never text — no change needed there.

## Live enum evidence (scratch fort, 2026-12-07)

Scratch stack: Xvfb :115, RPC 5015, HTTP 8800 (never bound — no
scratch daemon; direct RPC probes only), DF dir
`scratch/mood-detection-announcement-type/df`, state dir
`scratch/mood-detection-announcement-type/state`. Live :99 / 5000 /
8766 never touched; Mikey's machine asleep, live S2 untouched.

1. **Full `df.announcement_type` dump, 0–338**, on the clean base
   (`region2-00125-04-01`, paused, date 125-04-01): all 339 values
   resolve to names. Raw dump:
   `scratch/mood-detection-announcement-type/enum_dump.txt`.
   Insanity-adjacent values: only `94=BERSERK_CITIZEN`,
   `179=STRESSED_CITIZEN`, `180=CITIZEN_LOST_TO_STRESS`,
   `181=CITIZEN_TANTRUM`, `283=POSSESSED_TANTRUM`. No melancholy /
   raving / catatonic / insane / mad value exists.
2. **`df.mood_type` dump (same probe):** `-1=None, 0=Fey,
   1=Secretive, 2=Possessed, 3=Macabre, 4=Fell, 5=Melancholy,
   6=Raving, 7=Berserk, 8=Baby, 9=Traumatized` — grounds the
   insane ids 5/6/7 and `KNOWN_MOOD_TYPES` live.
3. **Full-vector scan of the Logem fort**
   (`region2-00125-04-12-00129-07-03`, loaded paused, date
   129-07-03, 1 citizen): all 1003 announcements scanned for
   insanity text. Raw output:
   `scratch/mood-detection-announcement-type/scan_insanity.txt`.
   13 insanity hits:

   | text | type | name |
   |---|---|---|
   | "Lòr Mebzuthkin, Carpenter is stricken by melancholy!" | 180 | CITIZEN_LOST_TO_STRESS |
   | "Amost Kàsushat, Metalsmith is stricken by melancholy!" | 180 | CITIZEN_LOST_TO_STRESS |
   | "Solon Bimlegon, Peasant is stricken by melancholy!" | 180 | CITIZEN_LOST_TO_STRESS |
   | "Catten Tiristkol, Planter is stricken by melancholy!" | 180 | CITIZEN_LOST_TO_STRESS |
   | "Bomrek Bêngengkadol, Herbalist has gone stark raving mad!" | 180 | CITIZEN_LOST_TO_STRESS |
   | "Mûthkat Gatizdumat, Dwarven Child has gone stark raving mad!" | 180 | CITIZEN_LOST_TO_STRESS |
   | "Logem Uzolònul, Farmer has gone stark raving mad!" (idx 995) | 180 | CITIZEN_LOST_TO_STRESS |
   | "Äs Oslanlumash, Miner has gone berserk!" | 94 | BERSERK_CITIZEN |
   | "Sazir Zozstukos, Miner has gone berserk!" | 94 | BERSERK_CITIZEN |
   | "Lòr Mebzuthkin, Carpenter cancels Strange Mood: Went insane." | 103 | CANCEL_JOB |
   | "Amost Kàsushat, Metalsmith cancels Strange Mood: Went insane." | 103 | CANCEL_JOB |
   | "Äs Oslanlumash, Miner cancels Strange Mood: Went insane." | 103 | CANCEL_JOB |
   | "Logem Uzolònul, Farmer cancels Eat: Went insane." (idx 994) | 103 | CANCEL_JOB |

   So: **melancholy + raving → CITIZEN_LOST_TO_STRESS (180),
   berserk → BERSERK_CITIZEN (94)** — 7/7 type-180 hits in the
   corpus are melancholy/raving texts, 2/2 type-94 hits are
   berserk. Deliberately NOT mapped: `STRESSED_CITIZEN` (179,
   "has slipped into depression..." — stressed, not insane),
   `CITIZEN_TANTRUM` (181, "is throwing a tantrum!" — tantrum,
   not insane), `POSSESSED_TANTRUM` (283), and `CANCEL_JOB`
   (103 — generic; every job cancellation carries it, so the
   "Went insane." cancel lines stay text-only). **Catatonic:**
   zero occurrences in the 1003-announcement corpus, so no type
   is observed for it; it stays in the text fallback, labelled
   as such in the code.

## The switch

`src/dfagent_harness/moods.py`:

- New `INSANITY_ANNOUNCEMENT_TYPES = frozenset(
  {"CITIZEN_LOST_TO_STRESS", "BERSERK_CITIZEN"})` with the live
  evidence in the comment, including the exclusions above.
- `assess_mood_outcome(..., reports=None)`: `reports` is a list
  of report mappings in the reports.lua shape (`{"text": str,
  "announcement_type": str | None}`). Per report (name-in-text
  gate kept): a type in the set → `failed_insane` with reason
  "announcement type X names the dwarf as insane (typed match
  on announcement_type)"; otherwise the `INSANITY_PHRASES`
  substring fallback. Malformed entries (non-dict, non-str text,
  numeric / missing / unknown type) are skipped / fall back,
  never a raise — same coercion rule as
  `day_events._coerce_announcement_type`. A non-list `reports`
  raises `ValueError`, consistent with the other arguments.
  `notes_text` behaviour is unchanged.
- `INSANITY_PHRASES` comment now says fallback-only, with the
  catatonic caveat.

## Live proof of the switched detector

`scratch/mood-detection-announcement-type/live_proof.py`, run
against the loaded Logem fort via `observe.collect` (RPC 5015).
Logem verified live first: `id=5073 mood=6 mood_name=Raving`,
`detect_moods([logem]) == []` (insane excluded, as designed).
His insanity announcement is idx 995 of 1003, inside
reports.lua's tail-20 window; the collected entry reads
`text='Logem Uzolònul, Farmer has gone stark raving mad!'
announcement_type='CITIZEN_LOST_TO_STRESS' type=180`.

- **TYPED:** `failed_insane` — "announcement type
  CITIZEN_LOST_TO_STRESS names the dwarf as insane (typed match
  on announcement_type)".
- **STRIPPED-TYPE control** (same live entries with
  `announcement_type` removed, i.e. an old collect):
  `failed_insane` — "report text names the dwarf with an
  insanity phrase (heuristic match on report substrings;
  announcement type missing or unrecognised)".
- **TANTRUM-ONLY control** (only Logem's live
  `CITIZEN_TANTRUM` entries): `unknown` — the exclusion holds.

## Tests

New tests in `tests/test_moods.py` (`TestAssessMoodOutcome`):
typed melancholy, typed reworded text (no insanity phrase —
proves the type decides), typed berserk, typed hit for another
dwarf ignored, `CANCEL_JOB` + insanity text falls back to the
heuristic, `CANCEL_JOB` + reworded text is `unknown`,
`STRESSED_CITIZEN` / `CITIZEN_TANTRUM` are not insane, and a
malformed-reports table (non-dict entries, non-str text, numeric
/ missing / unknown type) never raises. Plus a malformed-input
case: non-list `reports` raises, `[42]` does not.

- `tests/test_moods.py tests/test_day_events.py`: **181 passed,
  7 subtests passed**.
- Full offline suite (exact AGENTS.md invocation):
  **7445 passed, 2 skipped, 13 deselected, 1677 subtests
  passed** in 324.01s.
- `ruff check` on both changed files: **clean**. (`ruff format`
  would reflow both files including pre-existing regions —
  verified pre-existing by stashing; the repo gate is `ruff
  check`, and the new code matches the file's existing style.)

## Teardown

`scripts/teardown_scratch.py teardown --stack
scratch/mood-detection-announcement-type/stack.json`, exit 0:
"stack 'mood-detection-announcement-type' is DOWN (all pids
gone, ports free)". Verified independently afterwards: DF pid
53401 gone, launcher pid 53390 gone, Xvfb pid 52301 gone, RPC
port 5015 free, no `:115` socket. No scratch daemon was ever
started (direct RPC probes only). The other tracks' stacks
(snapshot-endpoint-live-proof, completed-ids-misbucket) were
never touched. Stack record:
`scratch/mood-detection-announcement-type/stack.json`.

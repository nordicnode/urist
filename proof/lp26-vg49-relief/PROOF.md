# LP-26 + VG-49 — relief lever executable on a breaking/non-working dwarf

Branch `track/lp26-vg49-relief` off `ebf040f`.
Scratch stacks :175–:180 / RPC 5075–5080, clean base
`region2-00125-04-01-clean`, recorded and torn down
verified (final teardown rc=0, stack DOWN, ports free).
Main fort (:99) untouched throughout.

## Root cause

VG-49: a breaking-point (stress category 0) dwarf takes no
work jobs at all (Logem, 68k+ ticks, zero work claimed
holding CARPENTER/STONE_CRAFT/COOK/HERBALIST/BREWER/PLANT;
need jobs Sleep/Drink still fire). Every queued-work relief
(craft 1f, meal 1g, slab 4a) therefore cannot execute on
him. Worse, holder counting excluded insane holders
(LP-21) but counted sane category-0 holders, so labor
wants read as met while queued work sat handless and
idle-hands stayed silent.

## Temple route — live-refuted (do not retry)

PrayOrMeditate was Logem's deepest need (focus −140660 ×2).
Hypothesis: hand-build a temple location
(`df.abstract_building_templest`) on a meeting-area zone
dedicated to the dwarf's deity; prayer is an own need job.
Live-probed struct facts: need carries `deity_id`
(Zulban 5411 deity 96, focus −13810; Mestthos 5412 deity
207); `df.temple_deity_type` Deity=0/Religion=1;
worldgen temples use Religion, flags bits 4,5, name
has_name type 21, desired_instruments 5; activity type 7 =
Prayer; no Pray job_type; no priest occupation.

Experiments (~110k ticks, Zulban pray focus staged to
−100000, disclosed): deity_type −1 / Deity 96 / Religion
222; walkable 3×3 meeting zone (dwarves congregated,
Socialize focus went positive); flags/name/instruments;
pos/site_owner_id/zone site_id; burrow isolation; labors
stripped; 11×11 zone. **Zero Prayer activities ever; focus
fell monotonically to −114190.** The all-in variant killed
the scratch DF on unpause — the INTEGRATION-LP26
crash-class risk confirmed. No temple code shipped.
Observe fields kept: needs emit `deity_id`, civzones emit
`location_id`/`location_type`/`location_deity`, so the
intervention line names the deity honestly and recognizes
an existing (e.g. UI-made) temple.

Correction: an interim commentary message on this track
claimed prayer worked (focus −100000 → −93975). That was
wrong; actual output showed no prayer, focus −102500. The
refutation above is the record.

## Fix shipped

- Holder counting excludes category 0 everywhere it
  decides hands: `idle._holders`, planner `_able_holder`
  (PLANT, labor wants 1b, MINE 1c, §11, forge). Category 1
  counts; unreadable stress fails closed.
- Rule 1h2 labor strip (`idle.labor_strip_step`): sane
  category-0 adult's non-relief labors toggled off, one
  per tick, deterministic (lowest citizen id, then labor
  name), priority 2, guard-boosted to 1, rides the safety
  net. Relief labors (STONE_CRAFT/WOOD_CRAFT/COOK/
  CARPENTER/MASON/DETAIL) exempt; silent with no other
  able adult (sole-citizen survival route, LP-21). The toggle is instant
  and needs nothing from the dwarf — executable on a
  non-working dwarf.
- Docs: STRESS.md §2.7, PLANNER.md rule 1h2 + temple row.

## Live proof (`live_proof.py`, :180/5080)

Staging disclosed: Zulban 5411 + Äs 5407 stress_level set
100000 (category 0 read back), labors set
BREWER/HERBALIST/PLANT/COOK (Logem shape), HERBALIST off
everyone else; Drink/Fish jobs suspended so mass idleness
holds on the 7-dwarf base. Staged stress alone does not
reproduce VG-49 wandering (a staged category-0 dwarf
claimed GatherPlants within seconds in run 1) — VG-49
non-claiming is the live-observed history, not reproduced
here.

- `designate_gather`: 25 shrubs, 19 GatherPlants jobs.
- Holder exclusion: only HERBALIST holders were the two
  breaking dwarves; `idle_hands_step` read 0 holders
  (want 4) and toggled HERBALIST on able Rakust 5408
  (`ok=True`). Before the fix holders read 2.
- Labor strip: `decide()` emitted one
  `needs:labor-strip:<cid>:<labor>` per tick; all six
  executed `ok=True` via `act()`; read back labors
  `['COOK']` for both dwarves (relief labor untouched);
  then silent.
- Claim leg not completed: scratch DF died on the watch
  unpause in two runs (concurrent scratch stack :181 +
  main fort, memory pressure; log shows Killed). Toggle +
  waiting jobs are proven; HERBALIST→GatherPlants claiming
  is established game mechanics (brew-short-live proof).
  Stated limit, not claimed.

## Verdicts

LP-26 and VG-49 stay OPEN. Landed: the executable relief
lever (labor strip) + holder exclusion, live-proven as
above; temple/prayer route refuted with evidence.
Remainder: PrayOrMeditate still has no route (needs a
real location-creation mechanism, not hand-built structs);
able-dwarf game halves (category-1 prevention,
multi-dwarf meal/slab) still owed.

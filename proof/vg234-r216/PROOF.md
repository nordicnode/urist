# vg234-r216 — VG-2/3/4 closure bar + R2-16 next-crime leg

Base: main `8d7770b`. Branch `track/vg234-r216`, worktree
`~/workspace/df-agent-harness-worktrees/vg234-r216`. VM only;
scratch stack Xvfb :98 / DFHack RPC 5001 / daemon HTTP 8770,
state dir `scratch/vg234-r216/state` (main checkout), DF dir
`scratch/m2-embark/df`, save = fresh copy of
`saves-clean/region2-00125-04-01-clean` as `vg234-clean`
(125-04-01, tick 101323, 7 citizens). Daemon loop-paused,
diary off, intervals parked. Main fort Zokunthob
(:99/5000/8766, DF pid 8192 throughout) never touched.
No merge/push/deploy. Scripts beside this file: `bringup.py`,
`probe_vg234_r216.py`.

Question per row: does existing evidence meet the proof bar
(`proof/valuation-fixes/PROOF.md` live-re-proof list for
VG-2/3/4; HANDOVER "next real S2 crime" for R2-16), and run
the missing live leg on scratch where it does not.

## VG-2/3/4 — existing evidence + one confirming live leg

The vg6-live side-evidence (region5 natural fort, 3,099
records: material_value 2,953 non-null, value_match
2,849 True / 250 False / 0 None, copper pick 44=44, no weight
refusals) already covered most of the owed list. Two gaps in
that record: the plain-goods subset behind value_match was
not separated (the 250 False are all clothing/armor), and
the iron label was stated for steel, not iron. This track
re-ran the exact sell-list surface on the paused clean base
(`observe.run_item_values_dump` -> `normalise_item_record` ->
`to_sell_list_goods` -> `trading.build_sell_list`, daemon
`can_trade` filter + unfiltered), 656 records in 9.7 s:

- **VG-2 (double-count):** copper pick x2: material
  `INORGANIC:COPPER`, material_value 2, base_value 44,
  value 44, estimated 44, value_match True — material is not
  multiplied in twice (old estimator: 88). Plain goods
  (quality 0, no decorations, not artifact): **602/602
  value_match True**. Overall 633 True / 23 False / 0 None;
  the 23 False are all decorated clothing (SHOES 14,
  GLOVES 4, PANTS 2, HELM 2, ARMOR 1), i.e. estimator-vs-live
  mismatch signal on decorated goods, with the live value
  authoritative — not the VG-2 double-count shape. Combined
  with region5 (copper/iron pick base=value, material 2/10),
  the owed "value_match True for plain goods" line is met.
- **VG-3 (material_value None / labels):** material_value
  non-null **572/656**; the 84 nulls are only REMAINS 82 +
  FISH 2, both material `UNKNOWN` (no material to value).
  Region5 nulls were likewise refuse-only (146:
  CORPSEPIECE/CORPSE/REMAINS). value_match None: **0** on
  both forts (was None everywhere). Iron anvil: material
  `INORGANIC:IRON`, material_value 10, base=value=estimate
  100, good labelled **`metal`** (was "stone" live).
- **VG-4 (weight 0):** weight_source `weight_field` on all
  656 records (calculateWeight still never returns in r8 —
  the Python clamp is the fix, as designed); weight-0
  records 372. **Zero weight refusals** in both the
  daemon-filtered list (23 offered / 37 refused) and the
  unfiltered list (69 / 41) — was 114 live refusals. Light
  goods offered at clamped weight: `chicory seeds`
  (daemon list) and, unfiltered, silk/leather clothing
  (dress, trousers, gloves, cap) at weight 1.

No valuation code change was needed; no defect exposed.
**VG-2, VG-3, VG-4 each meet the uniform bar and are
closable** pending coordinator gate (register flips are the
coordinator's).

## R2-16 — next-crime leg (scratch)

Baseline collect: justice_active False, officers empty,
crimes/incidents/punishments 0, counts all zero. Sheriff
appointed by the documented programmatic route (entity 601,
vacant SHERIFF row 10 filled with Zulban Rithgemesh hf
10615, inserted into `assignments_by_type[1]`); justice
section then reports him as LAW_ENFORCEMENT officer
(justice_active still False — it does not flip on appointment
alone). Manufacture, recorded plainly: citizens teleported
into a cluster at (95-98, 93-96, 175), Olon Medtobalod
(5409, ANGER_PROPENSITY 87) stress_level set to 500000,
others 0. (First attempt on a throwaway fort used Mestthos,
anger 44: he slipped into depression, no crime; stack torn
down and rebuilt fresh with the anger-ordered candidate
list. That fort's valuation leg reproduced the same numbers.)

Unpaused: CITIZEN_TANTRUM announcement at tick 102091, crime
recorded by tick 102483 (~12 s): id 0, mode 5 (Disorderly
Conduct, screen label), criminal 5409, incident 0 type 1
(Crime) linked by crime_id, victim unit 5416 (cat, on the
incident; crime struct victim_hf -1), needs_trial True,
sentenced False, punishment {prison_time 1, hammerstrikes 0},
counts crimes_total/open/shown 1, incidents matched/shown 1,
truncation flags False.

- `justice_event` baseline -> after: one `crime` event
  (id 0, mode 5, criminal 5409, needs_trial True,
  witnesses 0). After -> after: **[]** (no re-fire).
- Snapshot line + P1 `crime` attention item fired with the
  case summary; briefing attached.

### Defect exposed and fixed: undiscovered crime surfacing

The crime was **undiscovered**: flags.discovered False,
witnesses [], discovered_time -1 — and stayed undiscovered
for ~18k further ticks of running (checked to tick 124427).
Nobody reported the cat grab, so no justice-screen case
exists. Pre-fix surfacing nevertheless said "needs the
player's conviction; sentenced to 1 month(s) in prison",
attention appended "Awaiting player conviction", and the
briefing claimed the crime was "witnessed and reported" —
all false for this live shape. The punishment struct also
carries its prospective sentence from creation, so
"sentenced to" was wrong for every unsentenced case.

Fix (root cause, `justice.py` + callers): `discovered` and
`sentenced` flags are read strictly (`_crime_flag`,
malformed non-bool raises) and ride `detect_new_crimes`
records and `summarize_case`; summary wording is
"not yet discovered/reported — no case to convict until a
witness reports it" for undiscovered crimes and
"prospective sentence: ..." until the sentenced flag flips;
attention appends "Awaiting player conviction" only when
discovered is not False; the crime briefing no longer
asserts witnessed/reported; the planner's no-sheriff rule
ignores undiscovered-only cases. Tests use the live Olon
shape (mode 5, discovered False, 0 witnesses, victim 5416)
in test_justice / test_attention / test_planner.

Live re-verification on the same scratch crime (paused,
tick 124427): event carries `discovered: False,
sentenced: False`; summary/attention read "Case 0:
Disorderly Conduct — accused Olon Medtobalod, victim unit
5416, 0 witness(es); not yet discovered/reported — no case
to convict until a witness reports it; prospective
sentence: 1 month(s) in prison", with no awaiting-conviction
suffix.

**R2-16 next-crime mechanism: PASS** — a new crime on a
fort with a sheriff is detected edge-triggered, counted,
summarised, and surfaced in snapshot + attention, with no
re-fire. The literal HANDOVER wording ("next real S2
crime") can only be discharged on Zokunthob itself, which
this track must not touch; the mechanism it was waiting on
is proven here. **The R2-16 row as a whole is not closable**
under the design doc's six-item bar; exact remainder:
mandate readback + expiry path (bar 3), dungeon positive
case — a dungeon that counts its restraints (bar 4),
punishment event live firing (record shape proven
2026-12-04, branch unit-tested, never observed firing),
Cage build (Chain proven), guard-squad and interrogation
probes. None of those were this track's leg.

## Tests

- Focused: test_valuation + test_trading + test_justice +
  test_justice_probe_timeout — 389 passed (pre-fix);
  test_justice + test_attention + test_planner — 705 passed
  (post-fix, before new tests); new undiscovered tests
  included in the full run below.
- Full offline suite (exact AGENTS.md invocation):
  **8376 passed, 2 skipped, 13 deselected, 1927 subtests**;
  8 failures all in tests/test_install_supervisor.py
  TestInstallSupervisorStep2 — the known worktree-environment
  failures (same 8 pass in the main checkout, verified this
  track), unrelated to this change.
- Ruff clean on changed Python + proof scripts.
- Self-review: untrusted-input surface is the crime flags
  dict — non-bool discovered/sentenced/needs_trial raises
  (malformed test added); unknown flags degrade to None and
  keep the old surfacing (attention test fixture has no
  discovered flag and still awaits conviction). No new
  endpoint. Probe scripts are scratch-only (RPC 5001
  hardcoded); manufacture is lua precondition edits on the
  scratch fort only, recorded above.

## Teardown

Final stack recorded (`stack.json` in the scratch dir;
daemon 10001, DF 9964, Xvfb 9950; the first attempt's stack
— daemon 8967, DF 8932, Xvfb 8918 — was likewise torn down
rc 0 before the rebuild). `teardown_scratch.py teardown`
rc 0 ("stack 'vg234-r216' is DOWN (all pids gone, ports
free)"), `check` rc 0. Ports 5001/8770 free, only X99
remains, main DF pid 8192 still running on 5000/8766.

Verdict: VG-2, VG-3, VG-4 closable on the uniform bar.
R2-16 next-crime leg PASS with one surfacing defect fixed
and live-reverified; R2-16 row stays open for the named
remainder above.

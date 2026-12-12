# r2-16-rest — justice remainder legs

Base: main `b3b1e11` (pumps merge). Branch `track/r2-16-rest`,
worktree `~/workspace/df-agent-harness-worktrees/r2-16-rest`.
VM only; scratch stack Xvfb :98 / DFHack RPC 5001 / daemon HTTP
8770, state dir `scratch/r2-16-rest/state` (main checkout), DF
dir `scratch/m2-embark/df`, save = fresh copy of
`saves-clean/region2-00125-04-01-clean` as `r216rest-clean`
(125-04-01, tick 101323, 7 citizens). Daemon loop-paused, diary
off, intervals parked. Main fort Zokunthob (:99/5000/8766) never
touched. Scripts beside this file: `bringup.py`,
`probe_phase1.py` … `probe_phase9.py` (phase 8 = post-restart
rebuild + violation, phase 9 = punishment-event re-run; phase
10 output is phase9 script re-run with the guard squad present).

**VM restart mid-track**: at ~17:35 PT the VM/service restarted
during phase 7; both DF stacks died. The main stack
(`urist-stack.target`) was inactive afterwards — left to the
coordinator/supervisor, not touched by this track. Scratch was
rebuilt fresh (bringup, new pids daemon 4103 / DF 2716 / Xvfb
2628) and staging redone in phase 8; pre-restart results below
are from the first stack (daemon 31754 / DF 31724 / Xvfb 31705)
and were reproduced where they matter.

Manufacture, recorded plainly (scratch only): noble
appointments by the documented row-fill route (mayor Lòr 5410
pos 9, captain Zulban 5411 pos 7, sheriff Ral 5413 pos 6, on
entity 601) plus histfig position links inserted via
`df.new(df.histfig_entity_link_positionst)`; `justice_active`
set true by lua in phase 8 (see mandate leg — appointments and
links alone did not flip it); mayor `mandate_timeout` set to 1
to prompt mandate generation; mandate `timeout_counter` set to
`timeout_limit - 3` to force expiry (natural limits ~15–20k
counter units ≈ 150–200k ticks); raw-96 dungeon civzone
constructed by lua; fortress-guard squad constructed by lua
(phase 10). Everything else — mandate generation, expiry,
violation crime, sentencing, beating delivery, cage/chain
construction — is real game mechanics through the harness API.

## Per-leg verdicts

### Mandate readback + expiry — PASS

Mayor appointed by row-fill alone issued **no mandate in ~35k
ticks**; every citizen's `mandate_timeout` sat at 1000 and
never decremented, even set to 1. Root cause: the histfig
position link. It IS constructible — `df.new` with the type
object `df.histfig_entity_link_positionst` works (the string
name fails "invalid option", which is what the earlier probe
tried). After inserting mayor+captain links,
`getNoblePositions` reads both appointees, `mandate_timeout`
decrements (1 per 10 ticks), and at tick 140470 the mayor
imposed an export ban (NEW_MANDATE).

Live mandate shape (first ever read): **no `id`, no `flags`**;
`unit` pointer, `mode` int (**0 = Export, 1 = Make**,
announcement-proven; no `df.mandate_mode` enum in r8),
`item_type`/`item_subtype` ints (27/0 = SHIELD shield, 38/0 =
AMMO bolts), `mat_type`/`mat_index` -1, amounts 1/1,
`timeout_counter` counts once per 10 frames (counter 28 at
~285 ticks after creation), `timeout_limit` ~15–20k,
`punishment` compound `{hammerstrikes, prison_time,
give_beating}` (values vary per mandate: beating-only,
4 hammer + 4 months, 1+1, 5+2 all seen), `punish_multiple` 0.

Expiry: export ban forced to expiry → MANDATE_ENDS, mandate
gone, no crime (clean end). Make mandate expired unfulfilled
→ violation crime (below). Defects fixed: `mandates.lua` now
emits `unit_id`, `item_type_name`, `item_subtype_id`, and the
punishment compound (the generic dump carried none of them, so
`mandate_watch` reported item/mode_name/punishment all None);
`mandate_watch` names mode 0/1, item from the names, sentence
incl. `give_beating`; **dedup key** — with no mandate `id`, the
old whole-record key changed every poll as `timeout_counter`
ticked, re-firing mandate/mandate_expiring events for the
mandate's whole life. One stable `justice.mandate_key`
(identity fields only) now serves `mandate_watch`,
`justice_event`, and `events.DiffDetector._mandate_key`.
Live-reverified: watch reads Export / SHIELD
(ITEM_SHIELD_SHIELD) / beating sentence / ticks_left with the
×10 rule. Guild mode number still unproven, stays raw.

### Punishment-event live firing — PASS (two defects fixed)

Make-mandate violation with `justice_active` true: crime id 0,
**mode 0**, criminal Rakust 5408, discovered+sentenced at
creation, needs_trial False, victim_hf = mayor. The
`punishment` event did **not** fire on that run although the
entry was seen in polls: live `p.beating` is an **int counter**
(0 at sentencing, 10 in the beating phase), and the strict
bool validator raised, dropping the whole justice section in
`justice_event`. Fixed in both layers (probe coerces
non-zero → true; validator accepts non-negative int). Re-run:
crime + punishment events fired together on the violation
transition (criminal Mestthos 5412, officer sheriff Ral 5413,
prison_counter 3360, chain -1, victims [5410]), entry cleared
after the beating. Second defect on that run: the event fired
**twice** — `prison_counter` was in the dedup key and counts
down mid-sentence (3360 → 0). Key now excludes it.
Also fixed: **crime mode 0 was named "Bribery"** from the
`df.crime_type` enum in summaries/events — live mode 0 is a
production-mandate violation. Enum names 0–3 removed from
`CRIME_MODE_NAMES` (only live-mapped -1/0/5 remain) and the
probe no longer emits enum `mode_name`.

Caveat: violation sentencing required `justice_active` true,
which appointments+links did not flip in ~35k ticks (captain
only, then sheriff added, pop 7→16 after migrants). Phase 8
set it by lua as recorded manufacture. What flips it in real
play (load-time recompute per the 2026-12-04 sheriff proof,
first discovered crime, population threshold) is still open —
named remainder below. Without it, a Make mandate expired
unfulfilled with **no crime at all** (phase 6/7, twice).

### Cage build — PASS

Root cause of "Cage unproven": `FURNITURE_ITEMS` listed Cage
but no job spec could produce a cage item. Added `make_cage`
(MakeCage 120 live-probed, carpenter, 1 WOOD job_item, the
make_casket shape): queued job 87 at carpenter #7, cage item
appeared, `build_furniture Cage` built **Cage #8** at
(96, 104, 175); Chain #9 beside it at (95, 104, 175) from
stock. Reproduced after the VM restart. Also fixed
`build_furniture`'s precondition hint, which told the model
to `make_bed` for every kind; it now names the kind's own
make-job (make_cage for Cage, MakeChain manager order for
Chain, …). Catalog updated.

### Dungeon positive case — FAIL (raw-96 negative strengthened)

Chain #9 + Cage #8 inside a raw-96 civzone (#10, 94–97 ×
103–105 × 175, type reads back 96). Two prison sentences —
4 months + 4 hammerstrikes (Rakust, PunishmentReduced +
GotBeaten thoughts, 11 wounds) and 2 months + 5 hammerstrikes
(unit 5407, phase 10 with the guard squad present) — both
**downgraded to beatings**, `chain: -1` never assigned,
prison_counter 0 / beating 10 at first sight. Raw 96 is not
honoured as a dungeon by the sentencing path, or jailing
needs a further piece not yet identified (officer was the
sheriff both times, not the captain). `create_zone` gains no
dungeon kind; `jail_inventory.inside_dungeon` stays unknown.
Exact remainder: identify the real 47.05 dungeon designation
route (zone type value / room-from-restraint / screen state)
and prove a criminal actually chained there.

### Guard-squad probe — appointment creates none; readback PASS

Captain appointment (row + bucket + link) created **no squad**
(`squad_count` 0 throughout, assignment `squad_id` -1).
Constructed squad (df.new(df.squad), id 0, entity 601,
leader_position 7 / leader_assignment 9, alias "Fortress
Guard", 10 positions with captain occupant, ui + world squad
lists, histfig squad link, unit military squad fields) reads
back `{squad_count: 1, first_id: 0, first_name: "Fortress
Guard"}` — after fixing `first_name`, which was
`"<language_name: 0x…>"` (tostring of the name struct); probe
now reads alias, else translated name, else nil. Game-side
squad creation remains a UI/manufacture route; the harness
still has no squad-creation action (military scope).

### Interrogation probe — bounded, still open

InterrogateSubject = 242 (live df.job_type), `df.new(df.job)`
constructs, `dfhack.job.linkIntoWorld` exists — but
initiation is justice-screen UI (captain + open `needs_trial`
case), the harness has no route and must not invent one, and
no open case existed on this fort (mandate crimes are
sentenced at creation). No interrogation was run; the
Intelligence-tab read-back shape is still unproven. Exact
remainder: tantrum/murder open case + UI interrogation on
scratch, dump job/report/intelligence structures.

## Exact remainder for R2-16

1. Dungeon positive: real designation route + a criminal
   actually jailed (chain assigned, prison_counter serving).
2. `justice_active` flip mechanism in real play (appointments
   + links alone did not flip it; proof set it by lua).
3. Interrogation live flow + Intelligence read-back.
4. Guild mandate mode number; export-violation crime mode
   (hauler incrimination) — only Make mode 0 proven.
5. Literal next crime on Zokunthob (coordinator/live fort).

## Tests

- Focused: test_justice 135 passed; TestBuildFurniture 5
  passed (incl. new make_cage spec + Cage hint tests).
  New/updated tests use live shapes: export-ban mandate
  (mode 0, SHIELD, limit 19837), stable mandate key across
  counter ticks, int-beating punishment event, prison_counter
  dedup, mode 0/1 mandate names, crime mode 0 name.
- Full offline suite (exact AGENTS.md invocation): 8449 passed, 2 skipped, 13 deselected, 8 failed — all 8 the known worktree install-supervisor failures (pass in main; same set as vg234-r216). First run also caught make_cage missing from materials/postcondition/suspended_job tables + catalog over its 47,000 cap (exactly 47,000); rows added, prose trimmed to 46,952, re-run green modulo the 8.
- Ruff: clean on all changed Python + proof scripts.
- Self-review: untrusted-input surfaces are the mandates.lua /
  probe_justice.lua JSON — beating int normalised with
  negative still raising (malformed test), mandate fields
  validated by existing _opt_int paths, unknown mandate modes
  stay raw, unknown crime modes stay None. No new endpoint.
  Probe scripts are scratch-only (RPC 5001 hardcoded);
  manufacture is lua precondition edits on the scratch fort
  only, recorded above.

## Teardown

First stack (daemon 31754 / DF 31724 / Xvfb 31705) died with
the VM restart at ~17:35 PT. Rebuilt stack recorded
(`stack.json` in the scratch dir; daemon 4103, DF 2716, Xvfb
2628): `teardown_scratch.py teardown` rc 0 ("stack
'r2-16-rest' is DOWN (all pids gone, ports free)"), `check`
rc 0. Ports 5001/8770 free, :98 socket gone. Main fort was
down from the same restart (supervisor inactive) and was not
touched by this track.

Verdict: mandate readback+expiry, punishment-event firing,
and Cage PASS live with five root-cause fixes (mandate
probe/watch/key, beating validator, punishment dedup, crime
mode names, make_cage + furniture hint, guard first_name);
dungeon positive FAILS on raw-96 (negative strengthened);
guard-squad creation is not automatic on captain appointment
(readback proven); interrogation bounded-probed, still open.
R2-16 row stays OPEN for the exact remainder above.

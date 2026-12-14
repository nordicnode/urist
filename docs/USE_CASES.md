# Use-case enumeration (GOAL.md step 11, R2-32)

The "nail down use cases" principle demands the list be written
and each case proven against the design. This is that list.
Each case states: how the harness **detects** it, what the model
**reads**, the **action route**, how success is **verified**,
and the live **proof** on record. A case with no live proof says
so — UNVERIFIED here means exactly that, not "probably fine".

| # | Use case | Detection | Model read | Action route | Verification | Proof |
|---|----------|-----------|------------|--------------|--------------|-------|
| 1 | Threat approaching (hostile near fort) | poll-diff `threat`/`hostile_spawn`, attention ranking | snapshot threats + attention item | burrow/alert, squad station/kill orders | threat episode ends, no citizen death | `proof/safety-net-threat/`, `proof/r2-30-battle/` |
| 2 | Starvation / drink running out | stock thresholds + trends, `stock_low`, distress diagnostics | stocks, attention crisis, diary crisis lines | brew/cook/gather composed tasks, safety-net planner steps | stocks recover above threshold | `proof/safety-net-drink/`; M1 brew day (HANDOVER) |
| 3 | Mood spiral (stress climbing fort-wide) | per-dwarf stress/needs in units snapshot, distress pairs | attention distress lines, diary observations | needs relief (drink/food/sleep), clothing, rooms | stress trend falls, no tantrum crime | Partial: relief route live end to end 2026-12-14 (category-1 cohort, craft/socialize focus reset −60000→positive, category held, `proof/vg49-lp26-claim-mood/`); meal leg completed 2026-12-14 with manager appointed (order validated, PrepareMeal job dispatched, EatGoodMeal focus −60000→+394/+395/+394 after eating a >20☼/unit meal — cheap 12☼/unit biscuits did NOT satisfy, `proof/mood-meal-siege/`), crimes 0, category held, but mean stress still rose +51 over ~12.6k ticks — stress-trend verification bar not met |
| 4 | Siege | `invasion` bus event, hostile units, battle play-by-play | threats, battle record, diary story beat (R2-31) | military orders, burrow lockdown, traps/bridge | siege lifted, survivors counted | `proof/siege-defense/` (staged state), `proof/r2-30-battle/` (real units, battle replay), `proof/mood-meal-siege/` 2026-12-14 (3 real invader units: far-tier detection, Shelter burrow+alert executed, 7/7 citizens inside, near tier, stand-down executed, survivors 7/7; approach/lift staged — staged units have no army controller and do not approach); natural army invasion event + siege-through UNVERIFIED (R2-35) |
| 5 | Trade (caravan + liaison) | `caravan`/`caravan_departed` events, liaison meeting screen | trade snapshot, agreement presentation, meeting summary | depot build, move goods, buy/sell, agreement options | goods/wealth delta read back | `proof/trade-caravan-leg/`; meeting read `proof/r2-31-r2-32/` |
| 6 | Strange mood | `strange_mood` bus event (typed), mood stage tracking | attention mood line with insanity clock, diary story beat | claim workshop, supply materials | artifact produced or mood resolved | `proof/mood-detection-announcement-type/` (detection); artifact completion opportunistic |
| 7 | Forgotten beast / titan | hostile unit classification, announcement report | threats with race/name | military, burrow, seal caverns | beast dead or contained, deaths counted | UNVERIFIED live — no staged beast run on record |
| 8 | Flooding | water scan clusters, `flood` event + journal `flood_detected` | flood summary in attention + diary beat | drain task, doors/walls, pump route | re-scan shows fewer water tiles, `flood_cleared` | flood wiring live 2026-12-04 (HANDOVER); `proof/flood-probe-latency/` |
| 9 | Tantrum spiral | crime events (tantrum mode), stress, justice section | crime/punishment beats, justice read | sheriff, jail chain, needs relief | crimes stop, sentences served | `proof/vg234-r216/` (tantrum crime + jail); spiral-scale UNVERIFIED |
| 10 | Death investigation ("why did Urist die?") | unit_death, Store deaths + `diagnose_death` | diary death line with cause, history query | burial, slab, ghost handling | cause stated from record, corpse buried | diary death grounding (HANDOVER); burial live-proved |
| 11 | Migrant wave | `citizen_new` arrivals, population delta | arrivals count + names, diary arrival line | labors, bedrooms, food/drink scaling | newcomers housed/fed, no distress spike | arrivals journaling live (HANDOVER) |
| 12 | Mandate issued / expiring | `mandate` + `mandate_expiring` events | mandate read with deadline, diary beat | manager orders for mandated item | mandate fulfilled before timeout | mandate readback live (R2-16 remainder); fulfilment opportunistic |
| 13 | Hospital / wounded dwarf | wounds + health_flags in units snapshot, hospital zone | patient list (health flags decide, not wound count) with prescribed treatments | hospital zone, bed/table/chests, staffing + chief medical dwarf, soap/thread supply | wounds treated, dwarf recovers or dies recorded | Partial (proof/hospital-chain, proof/hospital-zone-registration): triage, zone, furnishing, staffing, CMD appointment, recovery, diagnosis, dressing/immobilize and supply hauling live-proved at a lua-created zone (ACTIVITY_ZONE registration root-caused and fixed 2026-12-14); suture completion blocked only by thread supply production (fort had zero usable thread), soap supply production still log-only |
| 14 | Fort fallen (game over) | export_region screen, `fort_ended` | loop stops cleanly, journal records the fall | none — resurrection is an operator reload | daemon stops, no spin on title screen | LP-16 live (HANDOVER) |

## Rules this enumeration enforces

- Every case must be detectable without the model hunting:
  the harness brings it as an event, an attention item, or a
  diary story beat (R2-31). A case only visible in raw state
  is a gap, filed in the register.
- Every case's verification is a read-back from live state,
  never the model's self-report.
- UNVERIFIED rows stay open work; they are not closed by this
  document. Closing one needs a live scratch proof cited here.

# PROOF — siege-defense

Branch: `track/siege-defense`, base main `1185c42`. Worktree:
`~/workspace/df-agent-harness-worktrees/siege-defense`.
Do NOT merge/push/deploy — coordinator gates. Main fort
(:99/5000/8766) untouched, left PAUSED loop_paused=true.

## Diagnosis (journal.db + events.jsonl, read-only)

- Tick 303966 (19:07 UTC): 28 undead humans spawn at
  (43-52, 0, z54), "The dead walk" popup, invasion event.
  Citizens at the surface camp ~(105, 99, z55): nearest
  hostile ~99 tiles = tier "far" -> response "none". No
  planner rule emitted shelter steps (documented gap in
  planner.py header); the model that tick chose brew+gather.
- Next decide tick 318224 (19:13 UTC, 14,258 ticks later —
  long task waits run unpaused, no hostile interrupt): 8
  citizens already dead (deaths from tick 310053), nearest
  hostile 9 tiles. Model improvised Shelter burrow
  (104-114, 99, z55, 11-tile surface line, ALL citizens
  assigned) + alert (decisions 487/488).
- Fort is a surface camp: wagon + 5 workshops + chair +
  farm plot, NO door to seal, no traps, no squad, no
  underground. A burrow restricts jobs, not movement, and
  stops no hostile — hostiles walked into the burrow.
  threat_hold fired at 4 tiles, then 1 tile. Fort conquered
  19:22 UTC; resurrection replay (alert re-raised decision
  499) fell again 19:36 UTC, 19 dead by decision 502.
- Secondary flaws: per-citizen burrow assignment outlives
  stand-down (jobs stay restricted after alert lowers);
  outside gather designations kept spawning during the
  siege (decision 500); no rule ever lowered the alert.

## Fix

Deterministic shelter rule in planner.decide() threat block
(`_shelter_decisions`): siege-scale hostiles (>=3) at ANY
distance, or 2+ at near/critical tier, emit P1
create_burrow (if missing; rect = padded/clamped bbox of
building centres excl. farm plots, else citizen positions;
assign_all_citizens=False) + set_civilian_alert. Clear map
with alert up emits the stand-down lower. Malformed/missing
burrows section = unknown, no decision, never a duplicate
create. This buys the early confinement the fort never got;
it is NOT a seal — a surface camp still needs a door/
underground/squad to survive 28 undead (named follow-up).

## Tests

- 7 new DecideShelterTests (far siege create+alert, existing
  burrow alert-only, alert-up silent, clear-map stand-down,
  lone far hostile silent, 2 near hostiles shelter,
  malformed burrows table). Threat+Shelter: 26 passed.
  planner+military+burrows: 728 passed. Ruff clean.
- Full offline suite (AGENTS.md invocation): 8506 passed,
  2 skipped, 8 failed — all 8 in test_install_supervisor
  (exit 7 preflight: worktree has no live DF saves for the
  live-save pointer resolve; same file passes 10/10 in the
  main checkout; this diff touches planner/tests/docs only).
  Pre-push self-review done: malformed burrows/buildings/
  citizens degrade to no decision, rect clamped >= 0.

## Live proof (scratch :121 / RPC 5021 / HTTP 8805 recorded)

Clean base region2-00125-04-01 loaded paused (7 citizens,
drink 38). Real collect; 28 far hostiles injected into the
collected state (disclosed staging — clean base has no
siege). decide() emitted create_burrow rect
[95,93,175,99,97,175] + set_civilian_alert; both executed
via actions.act against the scratch game, read back:
Shelter burrow id 0, 25 tiles, units=[] (unassigned),
civ_alert_idx=2. Alert-up decide silent. Clear-map decide
emitted stand-down; executed, civ_alert_idx back to 0.
LIVE PROOF PASS (scratch/siege-defense/live-proof.log).

Teardown verified: DF pid 2951 SIGKILLed, Xvfb pid 2700
SIGTERM exited, stack DOWN, check exit 0, ports 5021/8805
free, :121 socket gone. No daemon was started.

## Resume recommendation

Do not resume the restored 1051-09-24 fort until this rule
is merged+deployed AND a sealable shelter exists (dig
underground room + door, or wall the camp): the alert alone
delays a surface-camp wipe, it does not prevent it. On
resume, first actions should be the deep dig + door before
the next siege season.

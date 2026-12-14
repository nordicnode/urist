# PROOF — RR4-3 / R2-28 remainder: model-written synthesis + capture breadth

Branch `track/rr4-3-r2-28-synthesis-capture` off main `81a4c6b`.
VM only; main fort (:99/5000, daemon 8766) never touched — both
still listening after teardown. No merge/push to main, no deploy;
coordinator gates merge/deploy.

Row: R2-28 remainder after capture/synthesis/briefing (`5ae215d`):
synthesis was deterministic template lines; capture minted only
from outcome-verified food/drink deviations. This track wires the
model into synthesis (deterministic fallback) and broadens capture
to every outcome-verifiable production route. R2-28 stays OPEN:
acted-where-no-suggestion and idle ticks still do not mint, and
routes with no direct stock/building count (engraving, crafts,
animal state-guarded jobs, digging) still cannot verify.

## What landed

- Model-written synthesis: `reflection.reflect(...,
  synthesize_fn=...)`; the daemon wires
  `decision_llm.synthesize_text` (primary provider, one fallback
  leg on non-auth failure, single-attempt HTTP, runaway
  max_tokens guard) only under the llm decider with config
  `reflection_model_synthesis` (default on). Rule/external
  reflection never calls a provider. The model rewrites the
  deterministic record under strict validation: JSON
  headline/lines/by_event, same bounds (500/12x300/4x300),
  by_event kinds only from the deterministic set,
  counts/deviations/run carried unchanged from the record.
  Any failure — transport, auth, malformed or out-of-bounds
  reply — falls back to the deterministic synthesis with
  `model_error` naming why; reflection never fails on the
  model. Synthesis records `method: model` + model label;
  `reflection_run` journal line names the method/model_error.
  `POST /v1/reflection/run` uses the same wiring.
- Capture breadth: outcome tracker gains verification-only
  `production` routes — beds, coffins, cages, slabs, charcoal,
  bins, doors, tables, chairs, chests, cabinets, buckets,
  blocks, mechanisms, chains, corkscrews, pipes, nest boxes,
  ash, potash, lye, cloth, garments, weapons, bars,
  millstones, querns, chopped wood, workshop builds — each
  judged on a direct stock/building count the collect already
  reads (summary keys, usable items_by_type, building
  subtypes). Deliberately NOT in ROUTE_LADDERS: no escalation,
  no ban-drop, no planner behaviour change; the verdict is
  capture evidence, not policy. Rebuild/replay accepts the
  production need; status line reports production failed
  routes. Capture tags coffins/slabs/cages/charcoal to
  `unburied_dead`/`ghost`/`jail_short`/`fuel_out`; other
  production tactics tag nothing (offered on demand).
- Root-cause fix found by the proof: `reflection._read_journal`
  opened the journal `mode=ro`, which refuses a hot `-journal`
  left by an unclean daemon death ("attempt to write a
  readonly database"). The connection is now read/write (every
  query still a SELECT) so sqlite rollback recovery runs;
  pinned by a subprocess-kill hot-journal test.
- Docs: SKILLS.md, HARNESS_ROLE §2.8. Tests: production
  classify/metric/rebuild/no-ladder + subtype-sync pin,
  production deviation mint→promote→briefing, model synthesis
  accept/fallback/malformed table, hot-journal recovery,
  classify completeness allowlists updated (every job/task/
  workshop kind now classified or explicitly allowlisted).

## Live proof — scratch :98 / RPC 5001 / daemon 8770

Stack recorded (`scratch/rr4-3-r2-28/stack.json` in the main
checkout: daemon 71385, DF 71313, Xvfb 71298). Probe:
`probe.py` in this folder. Daemon loop RUNNING, `decider:
external`, `reflection_interval_s=5`, `reflection_threshold=5`.

- Loaded paused: 125-04-01, tick 101323, citizens 7, drink 38,
  bed_units 0.
- Suggestion in force: build a still first (job `build_still`);
  probe deviated with `task:make_bed {count: 1}` on loops 1–3
  (hal rows 7/10, ok=1).
- Outcome tracker verified two distinct production verdicts
  from the game: `production:beds via task:make_bed: bed_items
  0 -> peak 1` and `bed_items 1 -> peak 2`. Deviations:
  model_ticks 2, deviated 2, worked 2, rate 1.0.
- Capture minted then promoted `dev-task-make-bed-cd5a88c6d7`:
  successes [50501323→50505354, 0→1] and [50505354→50511028,
  1→2], fort `Erushtathtat (rr43-clean)`, verification metric
  `bed_items`, events [] (beds answer no briefing kind).
  Lesson evidence capture: `promoted skill
  dev-task-make-bed-cd5a88c6d7`. Game advanced 101323→111236.
- Model synthesis: scratch daemon stopped (SIGTERM grace
  expired under load, SIGKILL — which exposed the hot-journal
  defect above), then `reflect(force=True,
  synthesize_fn=decision_llm.synthesize_text)` over the live
  scratch journal/lessons: `method: model`, `model:
  llm:qwen4-35b-a3b`, headline/lines naming the promoted
  make_bed skill, the worked deviation (bed_items 1→peak 2),
  the repeated create_stockpile failure, and deviation rates;
  counts/deviations identical to the deterministic record.
- Fallback: same pass with a raising transport returned
  `method: deterministic` with `model_error: RuntimeError:
  probe-forced provider failure`, deterministic lines intact.

## Suite / ruff / teardown

- Offline suite (exact AGENTS.md invocation): 9223 passed, 2 skipped, 13 deselected, 1973 subtests.
- Ruff clean on changed src/tests/probe.
- Scratch torn down verified DOWN: teardown rc 0 (daemon
  already gone — probe-stopped; DF SIGKILLed by pid; Xvfb
  SIGTERM), check rc 0, ports 5001/8770 free, :98 socket gone,
  main 5000/8766 still listening.

## Honest limits

- Model synthesis prose is validated for shape/bounds/kinds,
  not truth: the prompt restricts it to the record and
  counts/deviations are carried mechanically, but a line can
  still misstate a lesson. It is advisory briefing text, never
  evidence; capture/promotion never read it.
- Production verdicts judge the route, not the actor (existing
  deviation semantics): a rule-engine make_bed in the window
  can supply the rise a deviation is credited with.
- Loose-stock metrics (bed_items, coffin_units, usable item
  counts) can miss a yield placed/consumed between collects;
  peak-over-window plus per-tick collects make that unlikely,
  and a miss is a failed verdict on a route that bans nothing.
- Acted-where-no-suggestion / idle-tick capture unchanged:
  counted or invisible, never minted.

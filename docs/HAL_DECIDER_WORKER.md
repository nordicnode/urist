# HAL decider worker — runner brief (hal-decider-bridge)

> **STATUS 2026-12-11: historical design, trial over.** The HAL
> external-decider trial described below has ended. The live
> decider is now `decider: "llm"` on the VM, FreeInference
> qwen4-35b-a3b primary with deepseek-v4-flash fallback
> (merged 2026-12-11, `08c2a02`); the stack on Mikey's machine
> is stopped and disabled, and no HAL producer currently posts
> from it (or anywhere). This brief is kept as the worker
> contract should the external bridge ever be revived. Producer
> state — who posts, host, process, cadence — is owned by the
> canonical "S2 decider — canonical state" block in
> `HANDOVER.md`, as superseded by its 2026-12-11
> "RESUMED ON VM" section; this brief does not own the
> scheduler and must not be read as claiming a current producer.

## What this was (historical, 2026-12-06 trial)

The live loop's decider was HAL, for a TEMPORARY trial (Mikey
2026-12-06 ~08:45 PT, "just for a while"). The daemon ran with
`decider: "external"` (Shape B, async inbox — see the design at
`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/hal-decider-bridge-design.md`):
the loop kept ticking on the rule engine, and HAL steered it
when a fresh HAL decision was waiting in the daemon's one-slot
inbox. The trial ended by flipping config `decider` back to
`"llm"` — exactly the rollback below, since executed (see
STATUS above; the provider chain is now qwen4-primary, not
the Free Pi path named in the original design).

## The worker (one visit; historical design)

A producer run — originally a scheduled decider cron; producer
state is owned by the canonical block (STATUS above: none
currently) — historically ran from the repo root on Mikey's
machine (the host in the examples below is that historical
arrangement, not a current endpoint):

```
.venv/bin/python scripts/hal_decider.py fetch \
    --daemon-url http://100.73.234.47:8766 \
    --state-dir ~/.config/df-agent-harness-scratch-s2
```

That prints one JSON object: the snapshot tick + age, the
loop tick, the exact model prompt (system + user — the same
input the model would have decided from), and the 20 most
recent journal decisions. The agent then:

1. Reads the prompt and the recent decisions (what the last
   ticks did, what failed, what is still open).
2. Decides up to the tick's action budget — at most 6 actions,
   the model's own cap, in the same action JSON the model
   returns (`{"action": ..., "kwargs": {...}, "reason": ...}`);
   the planner's per-tick execution cap still applies on top.
   An empty decision (`"actions": []`) is a legal idle tick,
   not an error — use it when nothing needs doing.
3. Writes the decision to a file and posts it:
   `{"base_snapshot_tick": <the snapshot tick it read>,
   "base_loop_tick": <the loop tick it read>,
   "actions": [...], "reasoning": "..."}` — then ends. It does
   NOT wait for the tick to consume the decision.
   **`base_loop_tick` is the PROMPT's loop tick
   (`prompt.loop_tick` from `GET /v1/decider/prompt`), not the
   top-level `loop_tick` from `GET /v1/snapshot`.** The two
   agree when the snapshot cache is current, but the snapshot
   endpoint's fresh path reports the last COMPLETED tick while
   the prompt endpoint always reports the cached stamp the
   decider's staleness clock is measured against — using the
   snapshot's value makes the decision look one tick older
   than it is (stale a tick early).
   ```
   .venv/bin/python scripts/hal_decider.py post --file decision.json \
       --daemon-url http://100.73.234.47:8766 \
       --state-dir ~/.config/df-agent-harness-scratch-s2
   ```
   `post` validates the shape locally (same validator the
   daemon route uses) before sending, and prints the daemon's
   reply (`ok`, `replaced` when it overwrote an older
   unconsumed decision).

## Cadence math (original design)

The loop ticks every ~1–3 min. The original design assumed the
worker visits every 5 min; observed cadence was recorded in the
canonical block. Under that assumption, a fresh decision is in
the inbox for roughly every 2nd–4th tick. HAL's share starts
around 25–50% of ticks, the rule engine covering the rest. A decision older than 2 loop ticks
is dropped by the daemon (`hal_decision_stale`) and the tick
falls back to rule — so a slow visit is a wasted visit, never
a stale order executed. The share can be read from the journal's
decider column (`hal` vs `rule` rows); the original design
reported it weekly.

## What the worker must NEVER do

- NEVER call FreeInference or Free Pi. The worker is a Muse
  agent deciding with Muse reasoning; the provider modules are
  not imported by `scripts/hal_decider.py` and no visit may
  shell out to them (no `freepi`/`freeinference` client, no
  M1 driver call). The whole point of the bridge is zero
  provider traffic in `external` mode.
- NEVER use MCP `act` as the autonomous path. It executes
  outside the tick and would race the planner's pause
  ownership. The inbox POST is the autonomous path.
- NEVER post a decision based on a stale snapshot: always
  `fetch` fresh in the same visit, and always send the
  `base_snapshot_tick` / `base_loop_tick` from THAT fetch.
- NEVER invent coordinates, ids, or values. Typed ids only
  (`bldg_<n>`, `job_<n>`, `item_<n>`, `unit_<n>`,
  `order_<n>`), copied from the observation — a bare number is
  rejected, and the dig site comes from the daemon, never from
  the worker.
- NEVER expose the bearer token: it is read from
  `DFH_AGENT_TOKEN` or `<state-dir>/token` and must never
  appear in chat, logs, or the decision file.
- NEVER touch the live daemon's config, the diary writer, or
  the provider code. No cron creation in this track — the original
  cutover assigned the scheduler to the coordinator/parent;
  producer state is owned by the canonical block.

## When HAL is unavailable

Worker fails, producer down, VM down, token expired, daemon
restarted: the inbox stays empty and every tick falls back to
the rule engine. The loop plays rule-only indefinitely and
never stalls. The original design had a progress-cron worker report HAL's
share of ticks in the last hour and flag 0% for over an hour
during the day; no such worker was verified in this session.
There is no paging HAL awake — the rule engine is the backstop,
by design.

## Rollback (executed 2026-12-11)

Flip config `decider` back to `"llm"` and restart the daemon.
This was done: the llm path resumed (now qwen4-35b-a3b primary,
deepseek-v4-flash fallback, on the VM); the bridge code stays in
the tree, inert, until the trial resumes or is removed.

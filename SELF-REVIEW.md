# Self-review — snapshot affordance layer (pre-push gate, 2026-12-05)

Change: new `src/dfagent_harness/affordances.py` (16 families, ground
truth only), the `affordances` snapshot section
(`assembler._affordances` / `_affordances_compact`, cut-order 90),
daemon plumbing (`farm_plan` = the previous tick's season plan,
`manager_present` from the per-tick nobles probe), the HTTP snapshot
route reading `_manager_present_cached` (never runs a probe while the
game may be unpaused), and 81 new tests. Code commits `7b08508` (layer)
+ `34ec767` (cook omitted when the manager verdict is unknown).

Why: Mikey's 2026-12-05 top priority — the snapshot must surface what
the AI can and cannot do up front, per action family, like a game UI
greying out a button and saying why. One mechanism, no new hint per
action, inside the catalog budget (no catalog prose changed).

## Critic pass (not author)

1. **One mechanism.** Every family is built by `affordance_items` from
   state the daemon already derives; the compact renderer shares the
   same items (no second decision path). The assembler only renders.
2. **Untrusted inputs.** `affordance_items(None)` returns `[]` (test at
   tests/test_affordances.py:689); a non-dict stocks/buildings reads as
   unknown and the family omits; every derived input (`sites`,
   `gather_box`, `gather_brewable_unmarked`, `dig_site`, `farm_plan`,
   `manager_present`, `trading`) has an explicit `None` case tested —
   `None` never becomes a guessed "ready" or "blocked".
3. **Error paths.** The section is behind the assembler's `_guard`, so
   any raise degrades to omission, never a dead tick; the daemon's
   probe failure reads `None` (families omit, never fatal); the HTTP
   route's accessor failure reads `None` (`_cached_manager_present`
   already degrades), never a 503.
4. **No extra probe.** The daemon passes the verdict from the probe the
   planner tick already runs; the route reads the cached verdict (a
   model-facing read may happen while unpaused, where the probe is not
   allowed). The cook/manager-order families omit on an unknown verdict
   — never "ready" on an unknown (this was `34ec767`, found in live
   testing before the merge).
5. **No stale docs.** The `assemble()` docstring documents both new
   parameters and the previous-tick convention; the daemon comment
   states why the probe count does not change; the route comment states
   why it must not probe.
6. **Budget.** No catalog prose added (driver compact 43,212/43,300 and
   live 37,257/37,500 untouched); measured snapshot cost +120 prompt
   tokens on the same state (A2d 26,038 → B2 26,158).
7. **Fixed in review:** a whitespace-only line left after the new
   `manager_present=` call in `daemon.py` (stripped; ruff was already
   clean but the line was noise in the diff).

## Findings the review records (not merged as fixed)

- **The farm family is absent while the planner loop is paused.** It
  reads `farm_plan`, the previous planner tick's season plan; a paused
  loop (the A/B configuration and the HTTP snapshot path) never derives
  one, so the family is omitted. The A/B's treatment arm then proposed
  two futile sunlit-plot crops — the exact family the section exists to
  gate. Queued in HANDOVER as the farm-family follow-up; the A/B
  verdict records it as the reason the section has not yet earned its
  keep on futility.
- **Day-window A/B arms are latency-bound.** One decision cycle spans
  ~9 game days (~37 s snapshot collection at ~200 ticks/s), so both
  post-fix arms fit only 2 decision ticks. The next comparison must use
  `--max-ticks`, not `--days`.

## Verification

- Offline suite (AGENTS.md invocation, worktree): see the HANDOVER
  entry's gate line; ruff clean (`All checks passed!`).
- Live: pristine 337-04-08 `/v1/snapshot` renders the section — 5 ready
  families, BLOCKED garments/slab/smelt/forge/charcoal with exact
  blockers and unblock steps (`/tmp/sa_b2_snap0.json`, 109,240 B).
- Live A/B: Arm A2d (main) 12 attempt records / 4 futile; Arm B2
  (branch) 6 / 2, both 33.3%; verdict and limits in HANDOVER.

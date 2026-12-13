# stone-supply — pre-push self-review

Reviewed full diff as critic before commit.

- Untrusted input: `stone_supply_steps` validates summary
  types, stone numeric, boxes via `_valid_box`, candidate
  list shape; malformed table test. `deep_column_tile`
  occupied entries validated via `_ints`, malformed ignored.
  Daemon occupied derivation guards dict/int shapes, skips
  malformed buildings. No new RPC surface.
- Error paths: unknown stone (None) silent; no site/pick/
  able miner -> held log, no blind dig; pile site failure
  retries standing; dig in-flight deficit estimate can only
  suppress, never force. Last-dwarf-insane: held log only.
- Duplication: labor toggle reuses wood_supply `_labor_step`
  (supply label parameter); dig plan reuses
  `stone_dig.next_dig_plan`; stockpile-state mirrors wood.
- Stale docs/comments: PLANNER.md stone section + expansion
  dig line updated; decision_llm derivation comment updated;
  held-band docstrings corrected after live change.
- Fixtures: live observe shape; expectation changes carry
  rationale comments (P2 dig aging, phantom stone, craft
  surplus, slab dedupe).
- Residual risks: boulder yield per deep room is low when
  boxes overlap dug space (mitigated, not eliminated);
  make_slab queue at the new mason not live-journaled (VM
  restart); HAUL_STONE/MINE toggles not live-exercised
  (holders already present in scratch fort), covered offline.

Suite: exact AGENTS invocation (main-checkout venv python,
PYTHONPATH=worktree src): 8924 passed, 2 skipped, 13
deselected, 1960 subtests passed.
Ruff: `ruff check src/ tests/ scripts/` clean.

# Pre-push self-review — farm-planting

Read the full diff as critic before push.

- Untrusted input: `farm_plan` dynamic candidates only accept
  str keys from a dict `crops`; non-dict crops/seeds fail closed
  as before. Daemon `_season_plan` sorts `by_plant` keys (JSON
  object keys, always str) and type-checks before appending.
  Guard filter ignores non-dict `planted` entries (junk-entry
  test retained in test_tasks mock). Lua probe pcall-guards
  species decode; unreadable species reports nil and never
  counts.
- Error paths: biome refusal stays precondition with fix;
  guard failure stays honest failure with re-run fix; probe
  failure still reported as unknown, not success. Outcome
  classify/record: task:farm maps to farm route for ban
  dropping, record excluded so a successful planting cannot
  ban itself via the plot-count metric.
- Empty-biomes edge: `want_biomes` empty set passes the gate,
  same as the old subset check. Underground plots unchanged
  (biome check skipped).
- Dynamic-crop ranking cannot displace staple/industrial:
  unlisted crops are variety tier; seed count only breaks ties
  inside the tier. Trees/shrubs excluded by live season flags.
- No duplicated blocks; stale comments updated (all-biomes
  docstrings, plant-object guard text, fallow fix text).
- No new endpoint; offline tests cover plan/action/task/
  outcome paths with live-shaped fixtures (plot #5 biomes,
  RYE 29 seeds, planted-seed probe shape).
- Ruff clean on touched files. Full offline suite (exact
  AGENTS.md invocation): result recorded in PROOF/commit.

Verdict: no blocking findings.

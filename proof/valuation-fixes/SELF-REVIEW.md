# Self-review — valuation-fixes

Re-read full diff as critic.

- Untrusted input: estimate_value validates material_value /
  base_value types even on paths that don't use them
  (malformed raises, never silently ignored); build_sell_list
  pre-pass skips malformed counts, main loop raises on them;
  `_essential_class` raises on non-str type, returns None on
  non-str name (loop then raises on name). Negative count now
  raises ValueError (was silently accepted).
- Error paths: no new endpoints; refusals are reasons in
  never_sell, malformed shapes raise — consistent with repo.
- Semantics checked: category/essential totals include
  refused goods (mandated food, artifact pick still count as
  fort stock — correct, they remain in the fort). Weight-0
  clamp is per stack in grouping, per group in build_sell_list
  fallback; density is a lower bound in both. Zero-value
  refusal also catches negative value. Toy axe (typed TOY)
  not essential; untyped name-only goods still guarded.
- Known limits (in PROOF): seeds reserve absent; two surplus
  groups jointly breaching reserve both offered (pre-existing
  per-group semantics); calculateWeight r8 failure unexplained
  and not guessed; Lua change has source-guard test only, no
  Lua interpreter on VM — live re-probe owed.
- Stale docs: valuation module + probe Lua + INTEGRATION
  settled-note updated; no other pure-base claims in changed
  files (grep checked).
- Fixtures grounded in live values (copper goblet base 20,
  picks 44/220, anvil 100/78) per gate rule.

Verdict: no blocking issues; live proof owed before VG-2/3/4/6
close in the register.

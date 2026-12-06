# SELF-REVIEW — brew-short-live-proof

Change: docs/proof only — `proof/brew-short-live/PROOF.md` and the
HANDOVER.md entry that records the brew-shortage gather injection as
live-proved and retires the owed row. No production code, tests,
scripts, catalog, or configuration changed.

## Critic pass (author re-read as critic)

- **Untrusted input:** none added. The proof records JSON produced by
  the harness's own routes and journal; no new parser or endpoint.
- **Error paths:** N/A (no code). The proof names the route's refusal
  (`ok:false`, `error_kind:precondition`) and the planner tick's
  `ok:1`; no error is hidden or reworded.
- **Numbers checked against artifacts, not memory:**
  - Pre-injection snapshot: drink 5, 14 stacks / 27 plants, 25 empty
    barrels, 2 stills — `/tmp/brew_short_pre_snapshot.json`.
  - Pre-injection `queue_job brew x14`: jobs 11254–11267 —
    `/tmp/brew_short_preinject_action.json`.
  - Next `brew x1`: refused, “need 15 in total … have 14 — gather
    plants first” — `/tmp/brew_short_secondsask.json`.
  - Held arithmetic: held 14, affordable 0, short true —
    `/tmp/brew_short_held_state.json`.
  - Planner replay: pre-fix 0 drink decisions, fixed 1 priority-1
    gather — `/tmp/brew_short_planner_replay.json`.
  - Live decision: id 32, priority 1, `designate_gather`, ok=1, 27
    shrubs, 25 jobs 11268–11292 —
    `/tmp/brew_short_injection_decision.json`; daemon log
    “tick 1 done: 16 decision(s), 1 ok … 92404ms”.
  - Post-tick: drink 5, 14 held, 25 gather jobs —
    `/tmp/brew_short_postinject_state.json`.
  - The gather route itself: 30 shrubs → 29 jobs; brewable 2→15,
    food 9→46 — daemon action response + `/tmp/brew_short_328_gathered_state.json`.
- **No stale docs:** the HANDOVER row and the owed-section bullet are
  consistent (the bullet is removed, not left contradicting the row);
  the `14ad01b` row's old “still unproven” paragraph is replaced, not
  duplicated.
- **No duplicated blocks:** one proof document, one HANDOVER row, one
  updated earlier row; no copied code.
- **No weakened claims:** the proof states the scratch-copy limit, the
  rule-decider limit, and the one-day tick-end unpause. It does not
  claim the live S2 fort itself was at drink 5.
- **Scratch hygiene:** only scratch DF `:102` / RPC 5002 / HTTP 8785
  were used; the live daemon 8766 and live fort pid 25808 were not
  touched. Scratch daemons stopped; the prefix-replay worktree is
  temporary and removed after the proof.

## Gate

- Exact AGENTS offline suite on this worktree: **6858 passed, 2
  skipped, 13 deselected, 1506 subtests** (`PYTHONPATH=$PWD/src`).
- `ruff check .`: **All checks passed.**
- No code/catalog change; the compact catalog is unchanged from main.

## Verdict

No issues found. Safe to merge as a docs/proof change.

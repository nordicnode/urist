# SELF-REVIEW — navigate-embark-guard (pre-push gate)

Re-read the full diff as critic. Findings and dispositions:

1. **Behaviour choice**: refuse vs clear vs Down-past. Clearing
   inside navigation would delete saves without knowing the
   region to keep or that the copy is disposable — rejected;
   `_clear_other_regions` before launch is the established
   contract, now enforced at the function. Down-past-Continue
   was the unsupported dirty-copy layout that broke nav twice
   on 2026-12-05 — removed.
2. **`_screen_name` parent walk** affects every caller
   (options-screen equality, embark waits, escape-to-title).
   A specific top screen returns itself, never its parent, so
   existing matches are unchanged; only generic-wrapper tops
   (load screen) change, from bare "viewscreen" to the real
   parent type. Live-verified on title, load, and embark
   screens in the proof run.
3. **Lua pattern**: `viewscreen_[%w_]+` — the `%w+` first cut
   truncated multi-underscore names and broke clean nav live;
   caught by the proof, fixed, re-proved. Python-side regex
   `viewscreen_\w+` already includes `_`.
4. **Untrusted/malformed input**: `df_dir` wrong type, empty
   string, missing dir, and unreadable save dir all refuse
   with named EmbarkError (table test covers type/empty/
   missing). Symlinked save dirs / symlinked world.sav count
   as fort-bearing (is_dir/is_file follow links) — correct for
   a guard: DF would offer Continue Playing for them too.
   Lua output parsing falls back to the stripped raw string
   on garbage, as before.
5. **Error paths**: refusal raises EmbarkError, which
   scripts/embark.py already catches (exit 1, named message);
   generate_scenario/screen_seeds let it propagate — same as
   any other nav failure there. No new endpoint, so no new
   endpoint test owed; offline tests cover both guard layers.
6. **Callers**: all three pass `df_dir=df_dir`; keyword-only
   in practice (after timeout), so positional callers are
   unaffected. docs/EMBARK.md signature + guard updated;
   module docstring's stale "Down once from Continue Playing"
   corrected. No README change (internal pre-game setup, not
   user-facing behaviour change beyond an honest refusal).
7. **Duplication**: `_fort_save_dirs` is not a copy of
   `_clear_other_regions`/`_is_world_dir` — it only detects
   world.sav dirs and deletes nothing; sharing would mean
   importing from scripts/ into src/, the wrong direction.

Pre-push review done; the one real defect found in review
(unreadable save dir propagating raw OSError, empty-string
df_dir scanning cwd) was fixed and covered before push.

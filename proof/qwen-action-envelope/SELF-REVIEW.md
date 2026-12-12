# qwen-action-envelope — self-review (pre-push gate, as critic)

Diff re-read in full after implementation. Findings:

1. **pull_lever collision (caught in design, pinned by test).**
   A blind strip of `priority` from kwargs would have eaten
   pull_lever's real bool parameter. Censused all 31 ACTIONS
   signatures: only pull_lever carries an envelope-named param,
   no `domain`/`goal_key` params, no `**kwargs`. The helper
   consults the named action's signature and leaves legal
   params in kwargs. Residual ambiguity: pull_lever with
   `priority: 2` (envelope-style int) stays a kwargs value and
   takes the existing validate_kwargs path — inherent, since
   the catalog documents that param; not silently reinterpreted.
2. **External path.** Fixing only parse_model_reply would leave
   the HAL/external inbox path (validate_decision_body ->
   _validate, no parse) failing the same way. Helper applied
   in both; idempotent; pinned by test_validate_promotes_
   without_parse.
3. **Untrusted-input types.** Helper guards non-dict entry and
   non-dict kwargs (returns entry unchanged, existing error
   paths downstream unchanged); non-string action name cannot
   reach the ACTIONS lookup. Wrong-typed promoted values are
   not pre-validated — _validate derives + journals them,
   pinned for all three keys.
4. **Both-places rule.** Envelope wins, documented in the
   helper docstring and pinned, including the partial-envelope
   case. An invalid envelope value still wins over a valid
   kwargs copy and is then derived+journaled — consistent,
   no silent rescue from the undocumented location.
5. **Unknown params still reject.** Tolerance is exactly the
   three envelope keys; pinned with `frobnicate` beside them,
   rejection names only it.
6. **Mutation.** Helper never mutates its input (copies entry
   and kwargs when lifting; returns entry itself when nothing
   to lift). Docstring corrected during review to say exactly
   that, and to note goal_key now journals like the others.
7. **goal_key note.** Present-but-invalid goal_key previously
   derived silently, unlike priority/domain. Now journals a
   model_validation note; absent stays silent. No existing
   test relied on the silence (full file + hal/m1 neighbours
   green).
8. **drain_flood / dig interplay.** Promotion runs before the
   drain kwargs-drop and dig rewrite in _validate, so nested
   metadata on those actions is kept as metadata instead of
   being dropped/rejected. No behaviour change for correctly
   shaped replies (helper is a no-op without nested keys).
9. **Prompt/catalog.** Addendum wording clarified with the
   exact shape; catalog checked — no envelope keys shown near
   action params except pull_lever's legitimate one, so no
   catalog edit. M1 prompt untouched (driver does not ask for
   envelope fields; its parse path just gets cleaner kwargs).

No other issues found. No live proof claimed: task forbade
starting DF/daemon/scratch; live confirmation is the next
qwen primary tick after merge.

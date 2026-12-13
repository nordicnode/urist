# Pre-push self-review — hunger-preemption

Read the full diff as critic before push.

- Untrusted input: drink rule reads citizens/jobs/stock through
  the same validated core as eat (non-int counter, malformed
  job, non-dict map all abstain; malformed-input tests added).
  Journal history query parameterizes the key prefix (no string
  interpolation into SQL). Lua helper validates job_id/suspend
  types as before; new ref-unit loop nil-guards `df.unit.find`.
- Error paths: detach failure still fails verification loudly
  (worker remains on re-read); `worker_after`/`detach` in detail
  name the route. Resume of a vanished job prunes via the
  shared prune. Ladder injection still runs through budget /
  backoff / failure-memory in the execute loop.
- Family credit: supply work cannot credit eat/thirst;
  boundary steps cannot credit supply or the gather-labor
  "both" need (`family_addressed` tightened, pinned by tests).
  Exact-target landing credits the boundary family carried in
  the tuple, not a hardcoded "food".
- No duplicated boundary logic: one `_needs_boundary_actions`
  core, one `_rebuild_suspended`, one map-normalization loop,
  one `_boundary_suspend_history`. Eat reason text verified
  byte-identical by test.
- Docs: PLANNER.md eat/drink section, catalog suspend/resume
  text, HANDOVER entry in same change. Stale claims fixed
  (Drink "serves readily", Haul* types, restart-loses-map).
- Residual risks stated: manual unlink is proven for
  GatherPlants (and resume re-dispatch); PickupEquipment /
  StoreItemInStockpile detach routes are removeWorker-first
  with unlink fallback, verification catches a non-detach.
  Carried-item state on unlink not separately probed.
  Drink resume deferred one tick by survival budget cap live,
  then landed — budget behaviour unchanged.

Findings fixed during review: family_addressed both-branch,
drink-map normalization missing, Lua multi-ref current_job
clearing. No remaining issues known.

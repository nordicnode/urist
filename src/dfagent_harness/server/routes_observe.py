from __future__ import annotations

import time
from http.server import BaseHTTPRequestHandler
from typing import Any, Optional

from .context import ServerContext
from .helpers import (_cursor_array, _error, _json,
                      _needs_still_site, _snapshot_cache_age_s,
                      _snapshot_cache_stale)


def _live_memory(ctx: ServerContext, attr: str
                 ) -> Optional[list[dict[str, Any]]]:
    """A daemon memory's live records for the snapshot route, or
    None when the daemon (or the memory) is absent. A memory
    that fails to read degrades to None — the route renders
    without the lines, never a failed snapshot."""
    if ctx.daemon is None:
        return None
    mem = getattr(ctx.daemon, attr, None)
    if mem is None:
        return None
    try:
        return mem.live()
    except Exception:  # noqa: BLE001 - no records is "no lines"
        return None


def _cached_manager_present(daemon: Any) -> Optional[bool]:
    """The daemon's last cached manager verdict, or None.

    The snapshot route must not run a nobles probe; it reads what
    the planner's last tick already paid for. An older daemon (or
    a test stub) without the accessor is unknown, never a failed
    snapshot.
    """
    if daemon is None:
        return None
    reader = getattr(daemon, "_manager_present_cached", None)
    if reader is None:
        return None
    try:
        verdict = reader()
    except Exception:  # noqa: BLE001 - unknown, never a failed read
        return None
    return verdict if isinstance(verdict, bool) else None


def _route_ghosts(state: Any, daemon: Any) -> list[dict[str, Any]]:
    """Ghosts for an on-demand route: live first, cache fallback.

    VG-16: the snapshot route used to pass only the daemon's
    ``_ghosts_cache``, which starts empty at daemon init and is
    only warmed inside the daemon's tick-snapshot path — so with
    the loop paused and no tick yet run since the restart, the
    on-demand snapshot reported "0 ghost(s)" while its own Units
    section listed 11 ghosts (found live 2026-11-30). The
    just-collected state already carries the structural
    ``units.ghosts`` list, so ``find_ghosts(state)`` reads it
    live with no extra RPC. When live observation sees nothing,
    fall back to the daemon's cache (the journal-seeded names the
    tick path warms — the fallback chain for states without a
    structural ghosts list). Never a union: a ghost laid to rest
    stays in the journal forever, so unioning the seeded names
    would keep targeting the dead after they are at rest (same
    rule as the daemon's tick path). Malformed input degrades to
    no ghosts, never a raise.
    """
    try:
        from ..slab import find_ghosts
        live = find_ghosts(state)
    except Exception:  # noqa: BLE001 - no ghosts is "no item"
        live = []
    if live:
        return live
    if daemon is not None:
        cache = getattr(daemon, "_ghosts_cache", None)
        if isinstance(cache, list) and cache:
            return cache
    return []


def attention(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # The attention section (world-model design §6.1): what is
    # wrong, what changed, what needs acting on — built live
    # from the poller's detector (its arrival record) and last
    # state. Needs the daemon's poller; without it there is no
    # diff record to build from. The surface level comes from
    # the CACHED areas only (never triggers a scan). The ghosts
    # ride the same live-first rule as the snapshot route
    # (VG-16): find_ghosts on the poller's last state, daemon
    # cache as fallback — this route used to pass no ghosts at
    # all, so its P0 item always read "0 ghost(s)".
    from .. import attention as attention_mod
    from ..spatial import estimate_tokens
    if ctx.poller is None:
        _error(handler, 503, "NO_POLLER",
               "attention needs the daemon's poller (its diff "
               "record); this server was started without one")
        return
    state = ctx.poller.last_state
    if state is None:
        _error(handler, 503, "NO_POLLER_STATE",
               "the poller has not collected a state yet")
        return
    t0 = time.monotonic()
    cached_areas = ctx.spatial_cache.get("areas")
    surface_z = (cached_areas or {}).get("surface_z")
    items = attention_mod.build_attention(
        state, ctx.poller.detector, surface_z=surface_z,
        ghosts=_route_ghosts(state, ctx.daemon),
        offerings=(ctx.daemon._briefing_offerings()
                   if ctx.daemon is not None
                   and hasattr(ctx.daemon,
                               "_briefing_offerings")
                   else None))
    text = "\n".join(it["text"] for it in items)
    _json(handler, 200, {
        "attention": items,
        "tick": (state.get("status") or {}).get("year_tick"),
        "source": "poller detector arrivals + last state",
        "cost": {"tokens": estimate_tokens(text),
                 "ms": int((time.monotonic() - t0) * 1000)}})

def snapshot(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # The per-tick assembled snapshot (world-model design
    # §6): a FULL paused collect folded through the Context
    # Assembler with the Store (diffing + trends) and the
    # poller's detector (attention). Areas + survey come from
    # the CACHE — except the still-site derivation below,
    # which warms the areas on demand when the cache is cold
    # (one ~15 s scan per daemon restart, only when the model
    # actually needs a site; M1 run #11 tick 1 proved an
    # empty placement section costs an idle tick). Needs the
    # game client.
    from .. import assembler, observe
    from ..read_safety import ReadRefused, paused_read
    if ctx.client is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "no DFHack client")
        return
    # Cached snapshot (snapshot-endpoint-intermittent-failure,
    # 2026-12-05): the daemon assembles the tick's snapshot in
    # the live=False wording on every tick (_record_snapshot's
    # peek) and stashes it on _last_http_snapshot, so this route
    # answers from the tick instead of a fresh collect. The
    # fresh collect takes 30-40 s on a mature fort (scratch
    # 2026-12-05: items 15 s, stocks 10 s, units 8 s,
    # buildings 8 s), so a 30 s client timed out on 18 of 20
    # attempts (4 of 5 with the loop paused, 14 of 15 in ticks
    # 1-3) while the server was still working, with no server
    # error — and the quicksave poll holds this lock for up to
    # 150 s+, so even a 120 s client would fail in that window.
    # The cached answer is labelled, never presented as fresh:
    # fresh=false plus the snapshot's tick and its age in
    # seconds, so a caller that needs current state can ask for
    # it. ?fresh=1 forces the old fresh-collect path below (the
    # same live=False wording); before the first tick there is
    # no cache and the route falls through to fresh.
    # Stale-cache guard (snapshot-section-starvation,
    # 2026-12-08): a cache older than SNAPSHOT_CACHE_MAX_AGE_S
    # (or of unknown age) is NOT served — the same tick was
    # served across multiple 5-minute decider visits at age
    # 889.6 s live, and the decider re-acted on it. The fetch
    # falls through to the fresh path: a paused/stalled loop
    # gets a current collect, a tick in flight answers the
    # retryable COLLECT_IN_PROGRESS 503 below. The pre-tick
    # warming gate is untouched (it keys on cache-None).
    if (query.get("fresh") or [""])[0] != "1" \
            and ctx.daemon is not None:
        cached = getattr(ctx.daemon, "_last_http_snapshot", None)
        if isinstance(cached, dict) \
                and isinstance(cached.get("snap"), dict) \
                and not _snapshot_cache_stale(cached):
            snap = dict(cached["snap"])
            snap["cost"] = {"tokens": snap["tokens"], "ms": 0}
            snap["fresh"] = False
            snap["snapshot_tick"] = cached.get("tick")
            snap["loop_tick"] = cached.get("loop_tick")
            snap["snapshot_age_s"] = round(
                _snapshot_cache_age_s(cached) or 0.0, 1)
            _json(handler, 200, snap)
            return
    t0 = time.monotonic()
    # Snapshot-cache warming (2026-12-07): while the loop is
    # running and no tick has recorded a snapshot yet, the fresh
    # path 503s instead of taking rpc_lock for its own collect.
    # The 97aea38 flag (_first_tick_in_flight) only covered the
    # window AFTER the first tick started (~+51-66 s after daemon
    # start); the ~50 s window between daemon start and the first
    # tick's flag was unguarded, and a fetch arriving there took
    # the free lock and ran its own cold collect (4.5-9.0 s on a
    # small scratch fort, 30-40 s+ on a mature one), delaying
    # cache-warm by +7 to +36 s — the Dec 6 deadlock shape,
    # narrowed to the pre-tick window (live proof
    # proof/snapshot-endpoint-live-proof/PROOF.md §4). The gate
    # is evaluated here, at fetch time, from the cache state
    # itself: the tick is the one that warms the cache this
    # fetch would wait on, so until it lands no fetch may take
    # the lock ahead of it. The cached path above is unaffected
    # (it takes no lock), and a paused loop never ticks, so its
    # fetches must still proceed — the m1_driver decision path
    # runs with the loop paused (they take the try-acquire path
    # below). A daemon without the attributes (older code, test
    # stubs) reads cache-None + paused, i.e. the old behaviour:
    # the fetch proceeds. Fail fast with a retryable 503; the
    # caller retries after the first tick lands and the cached
    # path above answers. The detail names the gate (warming)
    # so a 503 from the pre-tick window is distinguishable
    # from the lock-busy 503 below.
    if (ctx.daemon is not None
            and getattr(ctx.daemon, "_last_http_snapshot", None)
            is None
            and not getattr(ctx.daemon, "_loop_paused", True)):
        _error(handler, 503, "COLLECT_IN_PROGRESS",
               "the snapshot cache is still warming; retry after "
               "the first tick lands",
               {"warming": True})
        return
    # Never queue behind a collect already in flight: the fresh
    # collect holds rpc_lock for its whole duration (minutes cold
    # on a mature fort), so a blocking acquire here hangs the
    # fetch for that long and — worse — lets a fresh fetch barge
    # ahead of the planner thread already waiting on the same
    # lock (CPython's RLock is unfair). A busy lock reads as a
    # collect in flight: 503, never a hang. On a free lock the
    # fetch proceeds exactly as before. NOTE: acquire() then
    # release() — NOT `with ctx.rpc_lock:` — a successful
    # non-blocking acquire owns one level, and a `with` would
    # take a second level and leak one on exit.
    if not ctx.rpc_lock.acquire(blocking=False):
        # No detail: the route cannot say whether the first tick
        # is in flight (the 97aea38 flag is gone), and a
        # ?fresh=1 fetch landing in the second half of tick 1 —
        # cache already warm, lock held — would make a False
        # there a lie. The warming branch above is the one that
        # names its gate.
        _error(handler, 503, "COLLECT_IN_PROGRESS",
               "a snapshot collect is already in flight; retry "
               "shortly")
        return
    try:
        try:
            state = paused_read(
                ctx.client, lambda: observe.collect(ctx.client))
        finally:
            ctx.rpc_lock.release()
    except ReadRefused as exc:
        _error(handler, 503, "READ_REFUSED", str(exc),
               {"error": str(exc)})
        return
    except Exception as exc:  # noqa: BLE001
        _error(handler, 503, "GAME_NOT_RUNNING",
               "snapshot collect failed", {"error": str(exc)})
        return
    store = (ctx.daemon.store if ctx.daemon is not None
             and getattr(ctx.daemon, "store", None) is not None
             else ctx.default_store())
    detector = ctx.poller.detector if ctx.poller is not None else None
    # Free workshop sites for the suggestion: the model
    # stalls without a concrete build coordinate (M1 run
    # #6, "the observation gives no free ground
    # coordinates"). The snapshot derives sites when it
    # actually needs a still site and the cache is missing
    # or stale — the derivation is budget-bounded (120 s,
    # region5 stall 2026-12-04) and returns verified sites
    # only, so a slow RPC server cannot wedge the snapshot
    # the way an unbounded derivation wedged tick 1. The
    # build probe re-verifies the site at build time, so a
    # stale cached site is handled by the fix hint, not a
    # bad build.
    # (Both derivations warm the areas on demand when the
    # cache is cold after a daemon restart — M1 run #11
    # tick 1, where the placement section was empty and
    # the model burned an idle tick asking for
    # coordinates.)
    sites = None
    placement = None
    if ctx.daemon is not None:
        sites = getattr(ctx.daemon, "_sites_cache", None)
        placement = getattr(ctx.daemon, "_placement_cache", None)
        cache_at = getattr(ctx.daemon, "_sites_cache_at", 0) or 0
        if (sites is None
                or time.monotonic() - cache_at > 120):
            if _needs_still_site(state):
                try:
                    if ctx.rpc_lock.acquire(blocking=False):
                        try:
                            sites = ctx.daemon._derive_sites(state)
                        finally:
                            ctx.rpc_lock.release()
                        ctx.daemon._sites_cache = sites
                        # No _sites_cache_at refresh here:
                        # _derive_sites stamps derivation time,
                        # and a cross-tick cache hit must keep
                        # showing that true age (this 120 s gate
                        # then re-checks the cache, cheaply,
                        # instead of re-deriving).
                        placement = getattr(
                            ctx.daemon, "_placement_cache", None)
                    # Lock busy: the derivation is best-effort,
                    # never worth queueing behind the planner's
                    # tick for. A stale site is not served: like
                    # a failed derivation this reads as no build,
                    # and the tick derives sites itself, so the
                    # next fetch reads the warm cache.
                    else:
                        sites = None
                except Exception:  # noqa: BLE001 - no sites
                    sites = None  # is "no build", not fatal
        if placement is None:
            # General cold-cache warm: with a still already
            # built the still branch above does not run, so
            # after a restart the placement section would
            # still be empty and the model stalls asking
            # for bed/zone sites. get_placement warms the
            # areas on demand (once per restart) and
            # populates the placement cache; later ticks
            # read the cache, never re-derive.
            try:
                if ctx.rpc_lock.acquire(blocking=False):
                    try:
                        ctx.daemon.get_placement("workshop", 3, 3)
                    finally:
                        ctx.rpc_lock.release()
                    placement = getattr(
                        ctx.daemon, "_placement_cache", None)
                # Lock busy: the warm is best-effort; a contended
                # re-acquire never queues behind the planner's
                # tick for it.
            except Exception:  # noqa: BLE001 - no sites
                pass  # is "no build", not fatal
    try:
        # The areas cache holds the full derivation dict
        # (areas + graph + surface_blocks + ...); the
        # assembler takes the areas LIST. Passing the dict
        # made _areas slice a dict and fail with
        # KeyError slice(None, 15, None) (2026-11-26).
        # R2-1 intervention: the planner's active loop blocks
        # ride the snapshot (Attention, priority 1) so the model
        # sees what is blocked and why instead of repeating it.
        # The daemon's _record_snapshot passes the same list;
        # this route assembles fresh (it does not read the
        # Store's snapshot), so it must pass it too, or the
        # model — which reads via this route — never sees the
        # block. A missing planner (before start) means no loop
        # has been detected and the section is simply absent.
        loops = None
        deferred = None
        blocked = None
        stuck = None
        suppressed = None
        if ctx.daemon is not None:
            planner = getattr(ctx.daemon, "planner", None)
            if planner is not None:
                try:
                    loops = planner.loop_warnings()
                except Exception:  # noqa: BLE001 - no loops
                    loops = None  # is "no block", not fatal
                # Throughput step E: the deferred queue rides
                # the snapshot as the Work queue section, the
                # same way the loop blocks do — this route
                # assembles fresh, so it must pass it too, or
                # the model — which reads via this route — never
                # sees the pending work.
                try:
                    deferred = planner.deferred_queue()
                except Exception:  # noqa: BLE001 - no queue
                    deferred = None  # is "no queue", not fatal
                # Decider-queued-backoff (2026-12-02): the
                # planner's backoff rides the snapshot as the
                # Blocked section, the same way the loop blocks
                # and the deferred queue do — this route
                # assembles fresh, so it must pass it too, or
                # the model — which reads via this route —
                # never sees what the execute loop will refuse.
                try:
                    blocked = planner.blocked_goals()
                except Exception:  # noqa: BLE001 - no backoff
                    blocked = None  # is "no backoff", not fatal
            # Stuck-job visibility (2026-12-02): the diagnoser's
            # currently-stuck jobs ride the snapshot as the Stuck
            # jobs section, the same way the loop blocks, the
            # deferred queue, and the backoff do — this route
            # assembles fresh, so it must pass them too, or the
            # model — which reads via this route — never sees
            # that its jobs are stuck. A daemon without a
            # diagnoser (before start) leaves the section
            # unavailable, never a failed route.
            try:
                diagnoser = getattr(ctx.daemon, "_suspended_jobs",
                                    None)
                stuck = diagnoser.stuck_now() \
                    if diagnoser is not None else None
            except Exception:  # noqa: BLE001 - no diagnosis
                stuck = None  # is "no diagnosis", not fatal
            # Stuck-job part (b) v1: the suppression registry
            # rides the snapshot as the Suppressed line, the same
            # way the stuck jobs do — this route assembles fresh,
            # so it must pass it too, or the model — which reads
            # via this route — never sees what is suppressed.
            # A daemon without the registry (before start) leaves
            # the line absent, never a failed route.
            try:
                suppressed = ctx.daemon.suppressed_jobs_snapshot()
            except Exception:  # noqa: BLE001 - no registry
                suppressed = None  # is "no suppression", not fatal
        # LP-13 (VG-16): the ghost list rides the snapshot the
        # same way the loop blocks do — the daemon's
        # _record_snapshot passes its _ghosts_cache, and this
        # route assembles fresh (it does not read the Store's
        # snapshot), so it must pass it too, or the model —
        # which reads via this route — never sees the ghost
        # item. But the cache alone is NOT enough: it starts
        # empty at daemon init and is only warmed inside the
        # tick-snapshot path, so with the loop paused and no
        # tick yet run since the restart, the cache is cold and
        # the P0 item reads "0 ghost(s)" while Units lists 11
        # ghosts (found live 2026-11-30). The just-collected
        # state carries the structural units.ghosts list, so
        # the ghosts are derived LIVE from it first, with the
        # cache only as the fallback when live observation sees
        # nothing — never a union (a ghost laid to rest stays
        # in the journal forever). See _route_ghosts.
        ghosts = _route_ghosts(state, ctx.daemon)
        # Depot plan: the same fresh-assembly gap, found live
        # 2026-11-29 with the depot wiring — the daemon's
        # _record_snapshot passes its trading cache, this route
        # did not, so GET /v1/snapshot always rendered
        # "Trade: uncomputed" and the model never saw the buy
        # list, the depot plan, or its refusals.
        trading_cache = None
        decisions = None
        events = None
        patterns = None
        model_events = None
        if ctx.daemon is not None:
            trading_cache = getattr(ctx.daemon, "_trading_cache",
                                    None)
            # P1 (LLM live play, info-delivery review L1): the
            # route assembles fresh (it does not read the Store's
            # snapshot), so like the trading cache it must pass
            # the journal's recent decisions and the bus's recent
            # events itself, or the model — which reads via this
            # route — never sees the History/Events sections.
            # Same shape as the daemon's _record_snapshot: journal
            # rows are newest-first, _history renders the LAST
            # two, so reverse to chronological first. A missing
            # journal (before start) leaves the old empty
            # sections, never a failed route.
            journal = getattr(ctx.daemon, "journal", None)
            if journal is not None:
                try:
                    decisions = list(reversed(
                        journal.recent_decisions(limit=3)))
                except Exception:  # noqa: BLE001 - empty history
                    decisions = None
                # M1 (error surfacing): the same loop-pattern
                # lines the live decider gets — a wider journal
                # window than History's 3 rows, detected the
                # same way, so the HTTP snapshot and the tick
                # snapshot agree. A fetch failure leaves no
                # pattern lines, never a failed route.
                try:
                    patterns = assembler.detect_loop_patterns(
                        journal.recent_decisions(
                            limit=assembler.LOOP_PATTERN_WINDOW))
                except Exception:  # noqa: BLE001 - no patterns
                    patterns = None
                # M3 + M4 (error surfacing): the same
                # rejected-action / fallback lines the live
                # decider gets — the journal's recent daemon
                # events, filtered by kind and tick in the
                # assembler. A fetch failure leaves no lines,
                # never a failed route.
                try:
                    model_events = journal.recent_events(
                        limit=assembler.MODEL_EVENT_WINDOW)
                except Exception:  # noqa: BLE001 - no lines
                    model_events = None
            recent = getattr(ctx.daemon, "_recent_events", None)
            events = list(recent) if recent else None
        # R2-17: the mood probe runs on the daemon's planner tick,
        # not per snapshot read — attach the tick's cached probe
        # result so this fresh assemble agrees with the tick
        # snapshot the live decider gets. A missing cache means
        # no mood is active (or the probe has not run yet):
        # demands unknown, never guessed. The cache is cleared
        # by the tick when the mood ends or the probe fails, so
        # a stale demand never renders as current.
        if ctx.daemon is not None:
            _moods = getattr(ctx.daemon, "_moods_cache", None)
            if isinstance(_moods, dict) and _moods.get("active"):
                state["moods"] = _moods
        # Thread reachability (clothing-weave-reachability):
        # the daemon's latest probe_thread_reach result rides
        # the snapshot the same way the moods cache does — the
        # tick state carries it (the daemon hook fills
        # state["stocks"]), but this route assembles fresh from
        # a new collect (which never runs the probe), so without
        # the injection GET /v1/snapshot always rendered the
        # stocks headline thread count as weaveable and the
        # chain line said "chain clear" while the weaver's input
        # sat in the caverns. The cache is at most one tick
        # stale — the same convention as placement/sites — and
        # the tick hook refreshes it every tick, including the
        # cleared (unknown) state, so a stale reach never
        # renders as current. A daemon with no probe yet (before
        # the first tick) leaves the reach unknown, never a
        # guessed count.
        if ctx.daemon is not None:
            _reach = getattr(ctx.daemon, "_thread_reach_cache", None)
            if isinstance(_reach, dict):
                from ..thread_reach import apply_to_stocks
                apply_to_stocks(state.get("stocks"), _reach)
        # Flood (R2-14): the daemon's latest flood detection +
        # response plan ride the snapshot the same way the
        # trading cache does — the daemon's _record_snapshot
        # assembles from the tick state (which _detect_flood
        # fills), this route assembles fresh from a new collect
        # (which never runs the slow-cadence water scan), so
        # without the injection GET /v1/snapshot always rendered
        # "Flood: no water scan yet" and the model — which reads
        # via this route — never saw the flood (and the
        # re-assembly overwrote the tick's recorded flood
        # section in the Store). The cache is at most one tick
        # stale — the same convention as placement/sites — and
        # _detect_flood refreshes it every tick, including the
        # cleared state. A daemon with no detection yet (before
        # the first scan) leaves the section at its no-scan-yet
        # line, never a failed route.
        if ctx.daemon is not None:
            _flood = getattr(ctx.daemon, "_flood_detection", None)
            if isinstance(_flood, dict):
                state["flood"] = _flood
            _flood_plan = getattr(ctx.daemon, "_flood_plan", None)
            if isinstance(_flood_plan, dict):
                state["flood_plan"] = _flood_plan
        # Gather box (cold-cache, loop-paused): the daemon's
        # _gather_box is warmed only inside the planner tick
        # (fc19146), so with the loop paused (m1_driver mode) it
        # stays None for the whole run and the snapshot never
        # carries the gather family or the Gather line (A/B
        # 2026-12-05: absent in snap0 AND all 5 tick snapshots;
        # both arms' journals show zero gather_box_diag rows).
        # Derive once here from the just-collected state when the
        # loop is paused — the fc19146 warm-up, at the route
        # instead of the tick. One derivation per fetch (each fetch
        # is one decision tick in driver mode); the derivation sets
        # _gather_brewable_unmarked itself and journals a
        # gather_box_diag row. Never derived when the loop is
        # running — the tick owns the one derivation per tick, and
        # a pre-first-tick peek keeps today's cold read (the tick
        # warms it moments later). A failure leaves the cache cold:
        # no family, never a guessed box. paused_read: the probe is
        # a world-state read, so it runs verified-paused like the
        # collect (the route's collect already restored the entry
        # pause state, so the derivation re-verifies it).
        if ctx.daemon is not None and getattr(
                ctx.daemon, "_loop_paused", False):
            try:
                _derive = getattr(ctx.daemon, "_derive_gather_box",
                                  None)
                if callable(_derive):
                    with ctx.rpc_lock:
                        ctx.daemon._gather_box = paused_read(
                            ctx.client, lambda: _derive(state))
            except Exception:  # noqa: BLE001 - cold cache stands
                pass
        # Dig site (cold-cache, loop-paused -- the gather
        # family's sibling gap): the daemon's _dig_site is
        # warmed only inside the planner tick (61f55a2 tick-1
        # warm-up), so with the loop paused (m1_driver mode)
        # it stays None for the whole run and the snapshot
        # renders the fail-closed "Dig: no derived dig site"
        # line even when a site exists. Derive once here from
        # the just-collected state when the loop is paused --
        # the 61f55a2 warm-up, at the route instead of the
        # tick. One derivation per fetch (each fetch is one
        # decision tick in driver mode); the derivation reads
        # only tile classes (column_classes_at probes) and
        # sets _dig_site itself, designating nothing. Never
        # derived when the loop is running -- the tick owns
        # the one derivation per tick. A failure leaves the
        # cache cold: the fail-closed line, never a guessed
        # site. paused_read: the column probes are
        # world-state reads, so they run verified-paused
        # like the collect.
        #
        # The derivation needs the areas cache: it
        # early-returns None while the areas are not cached,
        # and the cache is itself warmed only in the tick
        # path (_warm_areas at daemon start runs before any
        # fort is loaded, so it finds nothing; the tick-time
        # warm never runs while paused) -- the first live
        # AFTER run proved it: Areas (0), derivation a
        # no-op. So warm the areas first, through the
        # daemon's own best-effort _warm_areas (no-op when
        # warm; the ~10-15 s scan runs once per restart,
        # then the cache rides -- the same on-demand warm
        # factory.py documents for the placement system).
        # The warm sits AFTER the gather block on purpose:
        # the gather derivation degrades gracefully without
        # areas and its proof ran with cold areas, so its
        # inputs stay exactly as proven. Side effect,
        # recorded: the snapshot's Areas section populates
        # too (the same data the live decider sees after
        # tick 1). A failed warm still derives -- the
        # derivation early-returns None on cold areas, so
        # the cache stays cold, never a guessed site.
        #
        # Third layer, found live: the start-time warm can
        # POISON the cache -- run before any fort is loaded,
        # get_areas caches the empty derivation (0 areas,
        # surface_z -1) as a truthy dict, and _warm_areas
        # treats any truthy dict as warm, so it no-ops
        # forever while the derivation still finds no
        # Surface (live: /v1/areas returned the cached 0
        # areas in 1.4 s; ?refresh=true re-scanned in 19 s
        # and found 29 areas, surface_z 65). When the
        # cached area list is empty AND a fort is loaded
        # (status focus dwarfmode/Default), refresh once
        # through ctx.get_areas(refresh=True): the scan
        # runs once per restart, then the cache rides. No
        # fort loaded means no refresh -- a title-screen
        # fetch must not pay a futile scan per fetch. A
        # failed refresh leaves the cache cold, exactly
        # like a failed derivation.
        if ctx.daemon is not None and getattr(
                ctx.daemon, "_loop_paused", False):
            try:
                _warm = getattr(ctx.daemon, "_warm_areas",
                                None)
                if callable(_warm):
                    with ctx.rpc_lock:
                        _warm()
                _cached = ctx.spatial_cache.get("areas")
                _listed = (_cached.get("areas")
                           if isinstance(_cached, dict)
                           else None)
                _focus = ((state.get("status") or {})
                          .get("focus")
                          if isinstance(state, dict) else None)
                if not _listed and _focus == "dwarfmode/Default":
                    _refresh = getattr(ctx, "get_areas", None)
                    if callable(_refresh):
                        with ctx.rpc_lock:
                            _refresh(refresh=True)
                _derive_dig = getattr(ctx.daemon,
                                      "_derive_dig_site", None)
                if callable(_derive_dig):
                    with ctx.rpc_lock:
                        ctx.daemon._dig_site = paused_read(
                            ctx.client, lambda: _derive_dig(state))
            except Exception:  # noqa: BLE001 - cold cache stands
                pass
        snap = assembler.assemble(
            state, store=store, detector=detector,
            areas=(ctx.spatial_cache.get("areas") or {}).get("areas"),
            survey=ctx.spatial_cache.get("survey"),
            sites=sites, placement=placement, loops=loops,
            ghosts=ghosts, trading=trading_cache,
            decisions=decisions, events=events,
            deferred=deferred, blocked=blocked, stuck=stuck,
            patterns=patterns, model_events=model_events,
            suppressed=suppressed,
            # M7: a peek, not the decider's snapshot — render the
            # accounting delta without marking it rendered, or a
            # read here would eat the live decider's line.
            accounting_consume=False,
            # GLM Tier 2: GET is a read — diff against the Store's
            # baselines without moving them, or two concurrent
            # GETs interleave baseline read/writes and a read
            # moves the live decider's baseline.
            diff_only=True,
            # The derived dig site (decider information,
            # 2026-12-02): the daemon's cached site, so the M1
            # model sees the same Dig section the live decider
            # gets — a dig it cannot see is a dig it guesses.
            # live=False (the default): the suggestion keeps
            # the task/POST text the driver's stall fallback
            # parses.
            dig_site=getattr(ctx.daemon, "_dig_site", None)
            if ctx.daemon is not None else None,
            # The derived gather box (gather-box guidance):
            # the daemon's cached box, so the HTTP snapshot's
            # LOOP line names the same alternative area the
            # live decider gets — a gather the model cannot
            # see is a gather it re-marks.
            gather_box=getattr(ctx.daemon, "_gather_box", None)
            if ctx.daemon is not None else None,
            # The same derivation's unmarked-brewable count, so
            # the route's Gather line names the count the live
            # decider gets — without it the line always reads
            # "(field count unknown)" (audit finding #8: the
            # route passed the box but not the count; proven on
            # scratch 2026-12-05, box [92, 17, 50, 102, 27, 50]
            # with 1199 shrubs known).
            gather_brewable_unmarked=getattr(
                ctx.daemon, "_gather_brewable_unmarked", None)
            if ctx.daemon is not None else None,
            # Blocked sites + picked-out gather areas
            # (verified-sites-and-gather): the memories' live
            # records, so the HTTP snapshot lists what not to
            # retry exactly like the live decider's snapshot.
            # A daemon without the memories (older state) reads
            # as no records, never a failed route.
            blocked_sites=_live_memory(ctx, "_blocked_sites"),
            picked_out=_live_memory(ctx, "_picked_out_areas"),
            # The attention's vertical-distance text ("174
            # levels below the fort") needs the fort's
            # surface z — without it _where returns "" and
            # the fix-6 gap text never reaches the snapshot
            # (found live 2026-11-27: demons at z1 flagged
            # [P2] with no level gap stated).
            surface_z=(ctx.spatial_cache.get("areas") or {}).get(
                "surface_z"),
            # Affordances: the daemon's cached season plan and
            # the last cached manager verdict, so the peek's
            # farm/cook/manager-order families match the live
            # snapshot's. The route must not RUN a nobles probe
            # (a model-facing read can happen while the game is
            # unpaused); _manager_present_cached reads the
            # verdict the planner's last tick already paid for,
            # and None (no probe yet) omits the manager-gated
            # families instead of claiming them ready.
            farm_plan=getattr(ctx.daemon, "_farm_plan", None)
            if ctx.daemon is not None else None,
            manager_present=_cached_manager_present(ctx.daemon),
            # R2-28 briefing fold-in, same offerings the tick
            # snapshot folds in.
            offerings=(ctx.daemon._briefing_offerings()
                       if ctx.daemon is not None
                       and hasattr(ctx.daemon,
                                   "_briefing_offerings")
                       else None))
    except Exception as exc:  # noqa: BLE001
        _error(handler, 503, "SNAPSHOT_FAILED",
               "assembler failed", {"error": str(exc)})
        return
    snap["cost"] = {"tokens": snap["tokens"],
                    "ms": int((time.monotonic() - t0) * 1000)}
    snap["fresh"] = True
    _planner = (getattr(ctx.daemon, "planner", None)
                if ctx.daemon is not None else None)
    # getattr, not .ticks: the planner always carries ticks
    # in production, but a stubbed planner in tests may not.
    snap["loop_tick"] = (getattr(_planner, "ticks", None)
                         if _planner is not None else None)
    # A fresh collect refreshes the tick cache: without this, a
    # stale-cache fall-through (loop paused/stalled) left the
    # stale entry in place, so the decider prompt route kept
    # 503ing on it and every snapshot fetch re-collected. The
    # stashed copy is the unlabelled assemble result, the same
    # shape _record_snapshot stashes; the tick path overwrites
    # it on its next tick either way.
    if ctx.daemon is not None:
        _stash = {k: v for k, v in snap.items()
                  if k not in ("fresh", "loop_tick")}
        ctx.daemon._last_http_snapshot = {
            "snap": _stash,
            "tick": snap.get("tick"),
            "loop_tick": snap["loop_tick"],
            "assembled_at": time.monotonic(),
        }
    _json(handler, 200, snap)

def cursor(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    if ctx.client is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "no DFHack client")
        return
    try:
        from ..ui import get_cursor
        with ctx.rpc_lock:
            out = get_cursor(ctx.client)
    except Exception as exc:  # noqa: BLE001
        _error(handler, 503, "GAME_NOT_RUNNING",
               "cursor read failed", {"error": str(exc)})
        return
    _json(handler, 200, {"cursor": _cursor_array(out.get("cursor"))})


def clothing(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # GET /v1/clothing (CLOTHING.md §14.2): the full clothing
    # detail — per-material thread/cloth/leather/dye counts, the
    # per-dwarf coverage table, garments on hand by slot and
    # wear, the chain status with the bottleneck named, the
    # workshop list, the labor coverage for the textile labors,
    # and the cloth/thread reserves. Reads from a FRESH collect,
    # not from a cache. The snapshot carries the summary; this
    # route carries the detail. 503 when the game is not
    # reachable or the collect fails.
    from .. import observe
    from ..clothing import compute_clothing
    from ..read_safety import ReadRefused, paused_read
    if ctx.client is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "no DFHack client")
        return
    try:
        with ctx.rpc_lock:
            state = paused_read(
                ctx.client, lambda: observe.collect(ctx.client))
    except ReadRefused as exc:
        _error(handler, 503, "READ_REFUSED", str(exc),
               {"error": str(exc)})
        return
    except Exception as exc:  # noqa: BLE001
        _error(handler, 503, "GAME_NOT_RUNNING",
               "clothing collect failed", {"error": str(exc)})
        return
    # Thread reachability (clothing-weave-reachability): the same
    # fresh-assembly gap as the snapshot route — this route
    # collects fresh (it never runs the probe), so without the
    # daemon's cached reach it would always render the reach
    # unknown and the bottleneck would name the unknown instead
    # of the stranded thread. Same pattern as the snapshot route.
    if ctx.daemon is not None:
        _reach = getattr(ctx.daemon, "_thread_reach_cache", None)
        if isinstance(_reach, dict):
            from ..thread_reach import apply_to_stocks
            apply_to_stocks(state.get("stocks"), _reach)
    summary = compute_clothing(state)
    if not summary.get("available"):
        _error(handler, 503, "CLOTHING_UNAVAILABLE",
               "stocks or units failed to collect")
        return
    _json(handler, 200, summary)


def industries(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # GET /v1/industries (docs/integrations/INTEGRATION-R2-20.md): the module's
    # chain_status output plus the headline numbers (fuel, ash,
    # anvil, blocks, wood, bars). Reads from a FRESH collect, not
    # from a cache. 503 when the game is not reachable or the
    # collect fails.
    from .. import observe
    from ..industries import chain_status
    from ..read_safety import ReadRefused, paused_read
    if ctx.client is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "no DFHack client")
        return
    try:
        with ctx.rpc_lock:
            state = paused_read(
                ctx.client, lambda: observe.collect(ctx.client))
    except ReadRefused as exc:
        _error(handler, 503, "READ_REFUSED", str(exc),
               {"error": str(exc)})
        return
    except Exception as exc:  # noqa: BLE001
        _error(handler, 503, "GAME_NOT_RUNNING",
               "industries collect failed", {"error": str(exc)})
        return
    summary = chain_status(state)
    if not summary.get("available"):
        _error(handler, 503, "INDUSTRIES_UNAVAILABLE",
               "stocks failed to collect")
        return
    stocks = state.get("stocks") or {}
    summary["headlines"] = {
        "fuel_units": stocks.get("fuel_units"),
        "fuel_by_kind": stocks.get("fuel_by_kind"),
        "ash_units": stocks.get("ash_units"),
        "anvil_units": stocks.get("anvil_units"),
        "blocks_units": stocks.get("blocks_units"),
        "blocks_reachable_units":
            stocks.get("blocks_reachable_units"),
        "wood_units": stocks.get("wood_units"),
        "wood_reachable_units":
            stocks.get("wood_reachable_units"),
        "rough_gem_reachable_units":
            stocks.get("rough_gem_reachable_units"),
        "metal_bar_units": stocks.get("metal_bar_units"),
    }
    _json(handler, 200, summary)


def trading(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # Trading state (TRADING.md §13.2): the full buy list, the
    # sell list, depot state, caravan state, broker state, and
    # the liaison agreement plan. Read from the daemon's trading
    # cache (computed once per planner tick from the full paused
    # collect) — no game read, so this route never pauses or
    # touches the clock. 503 when the daemon has not computed a
    # cache yet (before the first planner tick).
    #
    # The sell list is None with an explicit sell_status: it
    # needs a per-item value read (wealth.lua emits totals only),
    # which does not exist yet. No list is faked. The depot plan
    # rides the same response: the plan_depot result (or None)
    # + its status (summary, or the reason no plan exists).
    if ctx.daemon is None:
        _error(handler, 503, "NO_DAEMON",
               "trading needs the daemon's trading cache; this "
               "server was started without one")
        return
    cache = getattr(ctx.daemon, "_trading_cache", None)
    if cache is None:
        _error(handler, 503, "NO_TRADING_CACHE",
               "the daemon has not computed a trading cache yet "
               "(before the first planner tick)")
        return
    _json(handler, 200, {
        "buy": cache.get("buy"),
        "sell": cache.get("sell"),
        "sell_status": cache.get("sell_status"),
        "depot": cache.get("depot"),
        "depot_plan": cache.get("depot_plan"),
        "depot_plan_status": cache.get("depot_plan_status"),
        "caravan": cache.get("caravan"),
        "broker": cache.get("broker"),
        "leader_available": cache.get("leader_available"),
        "season": cache.get("season"),
        "next_caravan_race": cache.get("next_caravan_race"),
        "agreement_plan": cache.get("agreement_plan"),
        "agreement_presentation": cache.get("agreement_presentation"),
    })

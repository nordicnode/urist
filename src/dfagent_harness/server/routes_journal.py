from __future__ import annotations

from http.server import BaseHTTPRequestHandler
from typing import Any, Optional

from .context import ServerContext
from .helpers import _error, _json, _req_int


#: The ok filter's accepted spellings (route-level coercion; the
#: Journal takes a real bool).
_OK_TRUE = ("true", "1")
_OK_FALSE = ("false", "0")


def _coerce_ok(raw: Optional[str]) -> Optional[bool]:
    """Coerce the ?ok= query value to a bool, or raise ValueError
    (a 400) for anything else. None means "no ok filter"."""
    if raw is None:
        return None
    lowered = raw.strip().lower()
    if lowered in _OK_TRUE:
        return True
    if lowered in _OK_FALSE:
        return False
    raise ValueError(f"bad ok: {raw!r} (want true/false)")


def decisions(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # Decision-log step 2: the filtered read API for the window.
    # Pure SQLite read on the HTTP thread (Journal is locked, T2a);
    # newest first, cap 1000 like /v1/journal. Malformed filters
    # are 400s with the validation message, never 500s.
    if ctx.daemon is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "daemon journal is not available in this mode")
        return
    try:
        tick_start_raw = query.get("tick_start", [None])[0]
        tick_start = _req_int(tick_start_raw, "tick_start") \
            if tick_start_raw is not None else None
        tick_end_raw = query.get("tick_end", [None])[0]
        tick_end = _req_int(tick_end_raw, "tick_end") \
            if tick_end_raw is not None else None
        if tick_start is not None and tick_start < 0:
            raise ValueError("bad tick_start: negative tick")
        if tick_end is not None and tick_end < 0:
            raise ValueError("bad tick_end: negative tick")
        limit_raw = query.get("limit", [None])[0]
        limit = _req_int(limit_raw, "limit") \
            if limit_raw is not None else 100
        if limit < 1:
            raise ValueError(f"bad limit: {limit} is below 1")
        limit = min(limit, 1000)
        before_raw = query.get("before_id", [None])[0]
        before_id = _req_int(before_raw, "before_id") \
            if before_raw is not None else None
        if before_id is not None and before_id < 0:
            raise ValueError("bad before_id: negative id")
        domain = query.get("domain", [None])[0]
        ok = _coerce_ok(query.get("ok", [None])[0])
        rows = ctx.daemon.journal.decisions_query(
            tick_start=tick_start, tick_end=tick_end, domain=domain,
            ok=ok, limit=limit, before_id=before_id)
        total = ctx.daemon.journal.decision_count(
            tick_start=tick_start, tick_end=tick_end, domain=domain,
            ok=ok)
    except ValueError as exc:
        _error(handler, 400, "BAD_REQUEST", str(exc))
        return
    _json(handler, 200, {"decisions": rows, "count": len(rows),
                      "total": total})


def journal(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    if ctx.daemon is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "daemon journal is not available in this mode")
        return
    try:
        limit = int(query.get("limit", ["100"])[0])
    except ValueError:
        limit = 100
    limit = max(1, min(limit, 1000))
    # Daemon events (R3-P2-11): the rejection audit trail lives
    # in daemon_events (model_action_rejected, model_failure,
    # hal_decision_*), which this route never returned — the
    # reasons were durable in journal.db but queryable only by
    # opening the SQLite file by hand. ?event_kind=<kind>
    # returns that kind's rows (newest first, filtered in SQL
    # so an old rejection is not windowed out); ?events=1
    # returns all kinds. The decisions shape below is
    # unchanged when neither parameter is given.
    event_kind = query.get("event_kind", [None])[0]
    if event_kind is not None or "events" in query:
        if event_kind is not None and not event_kind.strip():
            _error(handler, 400, "BAD_REQUEST",
                   "bad event_kind: want a non-empty event kind "
                   "(e.g. model_action_rejected)")
            return
        try:
            events = ctx.daemon.journal.recent_events(
                limit=limit, kind=event_kind)
        except ValueError as exc:
            _error(handler, 400, "BAD_REQUEST", str(exc))
            return
        _json(handler, 200, {"events": events,
                              "count": len(events)})
        return
    kind = query.get("kind", [None])[0]
    decisions = ctx.daemon.journal.recent_decisions(limit=limit)
    if kind:
        decisions = [d for d in decisions
                     if d.get("domain") == kind]
    _json(handler, 200, {"decisions": decisions,
                      "counts": ctx.daemon.journal.decision_counts()})

def diary_read(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # The diary: entries parsed from diary.md in the daemon
    # state dir. No game read.
    from ..daemon import default_state_dir
    from ..diary import diary_md_path, parse_entries
    state_dir = ctx.daemon.state_dir if ctx.daemon is not None \
        else default_state_dir()
    md_path = diary_md_path(state_dir)
    entries = parse_entries(md_path.read_text()) \
        if md_path.exists() else []
    _json(handler, 200, {"entries": entries,
                      "count": len(entries)})


def history_read(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # Fortress history: season records from the daemon state dir.
    # No game read. Malformed filter values are a 400 with the
    # validation message, not a 500. A missing history dir returns
    # an empty list (query_history's contract).
    from ..daemon import default_state_dir
    from ..history import (
        causal_links, query_history, query_year_summaries,
        search_history)
    state_dir = ctx.daemon.state_dir if ctx.daemon is not None \
        else default_state_dir()
    try:
        year_raw = query.get("year", [None])[0]
        year = _req_int(year_raw, "year") \
            if year_raw is not None else None
        limit_raw = query.get("limit", [None])[0]
        limit = _req_int(limit_raw, "limit") \
            if limit_raw is not None else None
        season = query.get("season", [None])[0]
        kind = query.get("kind", [None])[0]
        dwarf_raw = query.get("dwarf", [None])[0]
        summary = query.get("summary", [None])[0]
        question = query.get("q", [None])[0]
        causal = query.get("causal", [None])[0]
        battle = query.get("battle", [None])[0]
        if battle is not None:
            # Battle play-by-play (R2-30): the siege replay from
            # persisted records -- battle events + shelter
            # decisions + Store deaths, chronological. year
            # narrows to one year, limit keeps the last N;
            # season/kind/dwarf/q/summary/causal are a second,
            # ambiguous view, so they are a 400 with battle.
            if battle != "1":
                raise ValueError(
                    f"bad battle: {battle!r} (want '1')")
            if season is not None or kind is not None \
                    or dwarf_raw is not None \
                    or question is not None \
                    or summary is not None or causal is not None:
                raise ValueError(
                    "battle=1 takes only year/limit filters")
            if ctx.daemon is None:
                _error(handler, 503, "GAME_NOT_RUNNING",
                       "daemon journal is not available "
                       "in this mode")
                return
            deaths = []
            try:
                for death in ctx.daemon.store.deaths():
                    row = dict(death)
                    uid = row.get("unit_id")
                    if isinstance(uid, int):
                        name = ctx.daemon._season_dwarf_name(uid)
                        if name:
                            row["name"] = name
                    deaths.append(row)
            except Exception:  # noqa: BLE001 - replay w/o deaths
                deaths = []
            since = (year, 0) if year is not None else None
            until = (year, 403199) if year is not None else \
                getattr(ctx.daemon, "_battle_last_clock", None)
            replay = ctx.daemon.journal.battle_play_by_play(
                deaths, since=since, until=until, limit=limit)
            _json(handler, 200, {"entries": replay["entries"],
                                 "count": replay["count"],
                                 "skipped": replay["skipped"]})
            return
        if causal is not None:
            # Causal links (R2-27): derived across season records
            # at query time. year/season/kind/dwarf narrow the
            # effect; q/summary are a second, ambiguous view, so
            # they are a 400 with causal, never silently ignored.
            if causal != "1":
                raise ValueError(
                    f"bad causal: {causal!r} (want '1')")
            if summary is not None or question is not None:
                raise ValueError(
                    "causal=1 takes only year/season/kind/dwarf/"
                    "limit filters")
            dwarf_link: Any = None
            if dwarf_raw is not None:
                try:
                    dwarf_link = int(dwarf_raw)
                except ValueError:
                    dwarf_link = dwarf_raw
            links = causal_links(
                state_dir, year=year, season=season, kind=kind,
                dwarf=dwarf_link, limit=limit)
            _json(handler, 200, {"links": links,
                                 "count": len(links)})
            return
        if summary is not None:
            # Yearly rolling summaries (R2-27): derived from the
            # season records at query time. Only year/limit narrow
            # them; the per-season filters would be ambiguous
            # against an aggregate, so they are a 400, never
            # silently ignored.
            if summary != "year":
                raise ValueError(
                    f"bad summary: {summary!r} (want 'year')")
            if season is not None or kind is not None \
                    or dwarf_raw is not None \
                    or question is not None:
                raise ValueError(
                    "summary=year takes only year/limit filters")
            summaries = query_year_summaries(
                state_dir, year=year, limit=limit)
            _json(handler, 200, {"summaries": summaries,
                                 "count": len(summaries)})
            return
        if question is not None:
            # General question retrieval (R2-27): every term must
            # appear in the record; hits carry their evidence.
            # kind/dwarf would narrow events a second way, so
            # they are a 400 with q, never silently ignored.
            if kind is not None or dwarf_raw is not None:
                raise ValueError(
                    "q takes only year/season/limit filters")
            hits = search_history(state_dir, question, year=year,
                                  season=season, limit=limit)
            _json(handler, 200, {"query": question, "hits": hits,
                                 "count": len(hits)})
            return
        dwarf: Any = None
        if dwarf_raw is not None:
            try:
                dwarf = int(dwarf_raw)
            except ValueError:
                dwarf = dwarf_raw
        records = query_history(state_dir, year=year, season=season,
                                kind=kind, dwarf=dwarf, limit=limit)
    except (ValueError, TypeError) as exc:
        _error(handler, 400, "BAD_REQUEST", str(exc))
        return
    _json(handler, 200, {"records": records, "count": len(records)})

def decisions_html(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # Serve the generated decisions.html as a page, same shape as
    # diary_html (decision-log step 3). The file is regenerated
    # after each planner tick's journal flush; a missing file
    # means no decision has been journalled yet.
    from ..daemon import default_state_dir
    from ..decisions import decisions_html_path
    state_dir = ctx.daemon.state_dir if ctx.daemon is not None \
        else default_state_dir()
    html_path = decisions_html_path(state_dir)
    if not html_path.exists():
        _error(handler, 404, "NOT_FOUND",
               "no decisions yet — the fort has not decided anything")
        return
    body = html_path.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)

def spectator_html(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # Serve the generated spectator.html as a page, same shape as
    # decisions_html (spectator GUI phase 1). The file is
    # regenerated after each planner tick that lands a decision or
    # an event; a missing file means no tick has rendered it yet.
    from ..daemon import default_state_dir
    from ..spectator import spectator_html_path
    state_dir = ctx.daemon.state_dir if ctx.daemon is not None \
        else default_state_dir()
    html_path = spectator_html_path(state_dir)
    if not html_path.exists():
        _error(handler, 404, "NOT_FOUND",
               "no spectator page yet — the fort has not ticked")
        return
    body = html_path.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)

def diary_html(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # Serve the generated diary.html as a page.
    from ..daemon import default_state_dir
    from ..diary import diary_html_path
    state_dir = ctx.daemon.state_dir if ctx.daemon is not None \
        else default_state_dir()
    html_path = diary_html_path(state_dir)
    if not html_path.exists():
        _error(handler, 404, "NOT_FOUND",
               "no diary yet — the fort has not lived a day")
        return
    body = html_path.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)

def memory_why(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # Death investigation: why did this dwarf die? The
    # Store's death record + diagnosis + the unit's history,
    # in plain words. No game read.
    try:
        unit_id = int(path[len("/v1/memory/why/"):])
    except ValueError:
        _error(handler, 400, "BAD_REQUEST",
               "unit id must be an integer")
        return
    store = ctx.daemon.store if ctx.daemon is not None \
        else ctx.default_store()
    deaths = [d for d in store.deaths()
              if d.get("unit_id") == unit_id]
    if not deaths:
        _error(handler, 404, "NOT_FOUND",
               f"no death recorded for unit {unit_id}")
        return
    death = deaths[-1]
    history = store.unit_history(unit_id)
    _json(handler, 200, {
        "unit_id": unit_id,
        "death": death,
        "history": history,
        "answer": (
            f"Unit {unit_id} died at tick "
            f"{death.get('tick')} ({death.get('cause')}). "
            f"History: {len(history)} daily samples; "
            f"last sample {history[-1] if history else None}."),
    })

def memory_summary(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # Re-grounding: the current situation + open problems +
    # recent failures, for a new session or a compacted
    # context. No game read — Store + Journal.
    store = ctx.daemon.store if ctx.daemon is not None \
        else ctx.default_store()
    journal = ctx.daemon.journal if ctx.daemon is not None else None
    summary: dict[str, Any] = {
        "deaths": store.deaths()[-5:],
        "trends": {},
    }
    for metric in ("drink", "food", "wood", "population"):
        pts = store.trend_samples(metric)
        if pts:
            summary["trends"][metric] = {
                "latest": pts[-1][1],
                "days_remaining": store.days_remaining(
                    metric, pts[-1][0]),
            }
    if journal is not None:
        # M2 journal-evidence: the rows now carry a detail
        # column (the full action evidence, e.g. 100+ job
        # dicts). The summary is a re-grounding read, not the
        # evidence endpoint — strip it here so one summary
        # does not drag kilobytes of job lists; the evidence
        # stays retrievable via /v1/journal and /v1/decisions.
        recent = [{k: v for k, v in d.items() if k != "detail"}
                  for d in journal.recent_decisions(limit=10)]
        summary["recent_decisions"] = recent
        summary["recent_events"] = journal.recent_events(
            limit=10)
        # Failures: decisions that did not work, most recent.
        # The journal stores ok as a SQLite int (0/1), and
        # ``0 is False`` is False in Python — an identity check
        # here matched nothing, so this list was always empty
        # and the re-grounding could never name a recent
        # failure (found live 2026-11-27, P0-3). Match both
        # the bool and the int forms; a missing ok is not a
        # failure, it is unknown, so it stays out.
        summary["failures"] = [
            {k: v for k, v in d.items() if k != "detail"}
            for d in journal.recent_decisions(limit=100)
            if d.get("ok") in (False, 0)][:5]
    _json(handler, 200, summary)

def diary_write(ctx: ServerContext, handler: BaseHTTPRequestHandler, query: dict[str, list[str]], path: str, body: Optional[dict[str, Any]]) -> None:
    # POST /v1/control/diary — write the diary entry for a
    # completed M1 day. The daemon's planner loop is paused
    # during M1 runs, so its day-boundary trigger never
    # fires there; the driver calls this at day-complete run
    # end instead. The summary is built from the Store +
    # Journal exactly like the daemon trigger; the driver's
    # own record (its decisions + the run's start/end stocks,
    # parsed from its snapshots) is merged in via
    # diary.merge_driver_record — the run's decisions are not
    # in the Journal and no trend samples are taken while
    # the loop is paused. The entry itself is AI-written
    # (diary.write_ai_entry) from the per-dwarf feed — the
    # template renderer is retired from the write path
    # (Mikey: it reads as a list, not a diary entry). The
    # driver's run-end citizens are recorded first, so the
    # feed has today's per-dwarf samples. write_ai_body is
    # idempotent per date, so a later daemon-trigger write
    # for the same day replaces rather than duplicates. On
    # model failure the day is skipped (503 DIARY_FAILED);
    # a template list is never written instead.
    if ctx.daemon is None:
        _error(handler, 503, "GAME_NOT_RUNNING",
               "diary needs the daemon")
        return
    day_start = body.get("day_start_tick")
    if not isinstance(day_start, int):
        _error(handler, 400, "BAD_REQUEST",
               "day_start_tick (int) is required")
        return
    year = body.get("year") or 0
    fort = body.get("fort_name") or ""
    from ..diary import (build_diary_feed,
                        merge_driver_record, write_ai_entry)
    from ..dwarves import record_citizens
    # FreeInference, not Free Pi (Mikey 2026-11-28; the Free Pi
    # diary writes failed every tick live with an SSL error,
    # and the daemon has no proxy vars without the service's
    # EnvironmentFile — fixed 2026-11-29).
    from ..freeinference import FreeInferenceClient
    try:
        citizens = body.get("citizens") or []
        if citizens:
            # The run-end citizens are the dwarves' state at
            # the end of the entry's day; clamp the stamp to
            # the day's last tick so the feed sees them as
            # the day's current sample (the run itself ends
            # part-way into the next day).
            tick_end = day_start + 1200 - 1
            record_citizens(ctx.daemon.store, tick_end,
                            citizens)
        citizens_start = body.get("citizens_start") or []
        tick_start = body.get("tick_start")
        if citizens_start and isinstance(tick_start, int):
            record_citizens(ctx.daemon.store, tick_start,
                            citizens_start)
        # Fresh stocks at the same moment as the run-end
        # citizens: the entry's closing numbers must come
        # from the same fresh run-end collect as the
        # per-dwarf samples, not a stale trend sample (run
        # 060346: the trend sample said drink 39, the live
        # game said 38 — two moments, two numbers). The
        # game is paused at run end, so this collect and
        # the citizens' values describe the same moment.
        # Best-effort: a failed collect falls back to the
        # driver's posted stocks, never fails the write.
        stocks_end = body.get("stocks_end") or {}
        stocks_fresh = False
        try:
            fresh = ctx.collect_section("stocks")
            stocks = (fresh or {}).get("stocks") or {}
            fresh_end: dict[str, Any] = {}
            for key, field in (
                    ("drink", "drink_units"),
                    ("food", "food_units"),
                    ("wood", "wood_units"),
                    ("stone", "stone_units")):
                val = stocks.get(field)
                if isinstance(val, int):
                    fresh_end[key] = val
            if citizens:
                fresh_end["population"] = len(citizens)
            if fresh_end:
                stocks_end = fresh_end
                stocks_fresh = True
        except Exception:  # noqa: BLE001 - best-effort
            pass
        feed = build_diary_feed(
            ctx.daemon.store, ctx.daemon.journal, day_start, fort,
            year,
            # Fort attribution (2026-12-04): the daemon's
            # resolved save dir is the fort this feed is for —
            # deaths attributed to another fort are excluded.
            # '' when never resolved: the year filter applies.
            fort_save_dir=getattr(ctx.daemon, "_vg36c_save_dir",
                                  None) or "",
            state_dir=ctx.daemon.state_dir,
            watch_log_path=getattr(ctx.daemon, "watch_log", None),
            run_logs_dir=(
                getattr(ctx.daemon, "repo_dir", None) / "logs"
                if getattr(ctx.daemon, "repo_dir", None) is not None
                else None))
        merge_driver_record(
            feed["summary"],
            decisions=body.get("decisions") or [],
            stocks_start=body.get("stocks_start") or {},
            stocks_end=stocks_end)
        # The merged stocks are the driver's (or the fresh
        # collect's), never the trend's: mark the provenance so
        # the writability guard below can tell fresh stocks
        # from the Store's single 04-01 trend sample.
        if stocks_fresh:
            feed["summary"]["stocks_source"] = "fresh"
        elif body.get("stocks_start") or body.get("stocks_end"):
            feed["summary"]["stocks_source"] = "run"
        # Writability guard (audit R2; the 04-05 retry class):
        # the old guard refused only a feed with NOTHING in it,
        # so a stale feed (04-01's dwarves, trend drink 39)
        # passed it and the model wrote from stale numbers.
        # feed_is_writable refuses a feed with no fresh
        # per-dwarf record, no usable lite record, no decisions
        # and only trend stocks. The numbers validator in
        # write_ai_entry stays the real protection for a feed
        # that has facts but a model that ignores them.
        from ..diary import feed_is_writable
        writable, why = feed_is_writable(feed)
        if not writable:
            _error(handler, 503, "DIARY_FAILED",
                   f"diary write failed: {why}")
            return
        path = write_ai_entry(FreeInferenceClient(),
                              feed, ctx.daemon.state_dir)
    except Exception as exc:  # noqa: BLE001 - best-effort
        _error(handler, 503, "DIARY_FAILED",
               f"diary write failed: {exc}")
        return
    _json(handler, 200, {"ok": True,
                      "date": feed["summary"]["date"],
                      "path": str(path)})
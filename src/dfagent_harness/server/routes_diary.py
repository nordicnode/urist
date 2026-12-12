"""HAL diary routes (hal-diary-writer).

The HAL diary writer is a Muse-agent worker (see
``docs/HAL_DIARY_WORKER.md`` and ``scripts/hal_diary.py``).
The daemon serves the day feed and validates/stores the
entry — the worker only ever posts prose, and no route here
calls FreeInference or Free Pi.

- ``GET /v1/diary/pending``: the diary days the worker owes
  (ended days after the last real entry, inside the Store's
  sampled range), oldest first. Read-only; works in either
  diary-writer mode.
- ``GET /v1/diary/feed?date=``: the day's prompt messages
  (``diary_prompt`` over ``build_diary_feed`` — exactly the
  feed the DeepSeek writer used), writability, and the gap
  detail when unwritable. A date is optional: no date means
  the oldest pending day.
- ``POST /v1/diary/entry``: ``{date, body}`` — the daemon
  rebuilds the day's feed, refuses a thin feed (422 + GAP
  marker), validates the prose with the SAME validator the
  DeepSeek writer met, and stores it with its ledger line.
  A validation failure writes a GAP marker and returns 422;
  an entry never lands unvalidated.
- ``POST /v1/diary/gap``: ``{date, reason}`` — the worker's
  explicit GAP for a day it cannot write honestly.

Feed/entry/gap require config ``diary_writer ==
"external"`` (409 ``DIARY_WRITER_NOT_EXTERNAL`` otherwise),
so the HAL worker can never race the DeepSeek writer while
the daemon owns the diary. Rollback is a config flip:
``diary_writer`` back to ``"llm"`` and ``diary_enabled`` to
``true``. A real entry is never overwritten through these
routes — a GAP marker may be replaced by a later real
entry, a real entry never is.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler
from typing import Any, Optional

from ..diary import (
    TICKS_PER_DAY,
    TICKS_PER_YEAR,
    build_diary_feed,
    date_str,
    date_words,
    diary_prompt,
    failure_reason,
    feed_gap_detail,
    feed_is_writable,
    has_real_entry,
    last_real_entry_date,
    parse_diary_date,
    pending_diary_days,
    rejected_text_note,
    store_validated_entry,
    validate_hal_entry_body,
    validate_hal_gap_body,
    write_gap_marker,
    write_failure_marker,
)
from .context import ServerContext
from .helpers import _error, _json


def _diary_writer(ctx: ServerContext) -> str:
    """The daemon's diary-writer mode: ``"llm"`` (default) or
    ``"external"``. A daemon without a config is treated as
    ``"llm"`` — the HAL routes stay closed unless the mode
    was explicitly flipped."""
    daemon = ctx.daemon
    if daemon is None:
        return "llm"
    cfg = getattr(daemon, "config", None)
    return getattr(cfg, "diary_writer", "llm") or "llm"


def _require_external(ctx: ServerContext,
                      handler: BaseHTTPRequestHandler) -> bool:
    """True when the HAL diary routes may run: a daemon is
    present and its diary writer is ``"external"``. Sends the
    503/409 and returns False otherwise."""
    if ctx.daemon is None:
        _error(handler, 503, "NO_DAEMON",
               "diary needs the daemon")
        return False
    if _diary_writer(ctx) != "external":
        _error(handler, 409, "DIARY_WRITER_NOT_EXTERNAL",
               "the diary writer is not HAL: config "
               "diary_writer is not 'external'")
        return False
    return True


def _now_tick(ctx: ServerContext) -> Optional[int]:
    """The Store's latest sampled tick (absolute), or None
    when the Store has never sampled."""
    store = getattr(ctx.daemon, "store", None)
    getter = getattr(store, "latest_sample_tick", None)
    if not callable(getter):
        return None
    try:
        tick = getter()
    except Exception:  # noqa: BLE001 - no samples is a 503
        return None
    if isinstance(tick, int) and not isinstance(tick, bool):
        return tick
    return None


def _first_sampled_day_start(ctx: ServerContext) -> Optional[int]:
    """The absolute day start of the Store's first sampled
    day, or None when nothing was ever sampled."""
    store = getattr(ctx.daemon, "store", None)
    getter = getattr(store, "earliest_unit_tick", None)
    if not callable(getter):
        return None
    try:
        earliest = getter()
    except Exception:  # noqa: BLE001 - no samples is a 503
        return None
    if isinstance(earliest, int) and not isinstance(earliest, bool):
        return (earliest // TICKS_PER_DAY) * TICKS_PER_DAY
    return None


def _current_date(now_tick: int) -> str:
    return date_str(now_tick % TICKS_PER_YEAR,
                    now_tick // TICKS_PER_YEAR)


def _journal(ctx: ServerContext) -> Any:
    return getattr(ctx.daemon, "journal", None)


def _log(ctx: ServerContext, kind: str, detail: str) -> None:
    journal = _journal(ctx)
    if journal is None:
        return
    try:
        journal.log_event(kind, detail)
    except Exception:  # noqa: BLE001 - logging never fails a route
        pass


def _check_date(ctx: ServerContext, handler: BaseHTTPRequestHandler,
                date: str) -> Optional[tuple[int, int, int]]:
    """(year, day_start_tick, absolute_day_start) for a HAL
    diary date, after the guards every date-taking route
    shares: the date parses, the day has ended, the day is
    inside the sampled range, and no real entry already
    exists for it. Sends the error and returns None on any
    failure."""
    try:
        year, day_start, abs_start = parse_diary_date(date)
    except ValueError as exc:
        _error(handler, 400, "BAD_REQUEST", str(exc))
        return None
    now = _now_tick(ctx)
    if now is None:
        _error(handler, 503, "NO_SAMPLES",
               "the Store has never sampled; no diary day exists")
        return None
    current_start = (now // TICKS_PER_DAY) * TICKS_PER_DAY
    if abs_start >= current_start:
        _error(handler, 409, "DIARY_DAY_NOT_ENDED",
               f"diary day {date} has not ended yet "
               f"(current day is {_current_date(now)})")
        return None
    first_start = _first_sampled_day_start(ctx)
    if first_start is None:
        _error(handler, 503, "NO_SAMPLES",
               "the Store has never sampled; no diary day exists")
        return None
    if abs_start < first_start:
        _error(handler, 409, "DIARY_DAY_BEFORE_RECORD",
               f"diary day {date} predates the first sampled day; "
               "no feed data exists for it")
        return None
    if has_real_entry(ctx.daemon.state_dir, date):
        _error(handler, 409, "DIARY_ALREADY_WRITTEN",
               f"diary day {date} already has a real entry")
        return None
    return year, day_start, abs_start


def _build_feed(ctx: ServerContext, day_start: int, year: int
                ) -> dict[str, Any]:
    """The day's feed, built exactly as the daemon trigger
    builds it — Store + Journal + day events, same arguments
    — except for one deliberate deviation (STATE.md Q4): NO
    fresh-stocks merge. The trigger merges this tick's fresh
    stocks for the most recent ended day only, which would
    make the feed at POST time differ from the feed at FETCH
    time; the HAL feed for an ended day is deterministic from
    Store/Journal alone, so the feed the worker wrote from
    and the feed the validator checks are identical."""
    daemon = ctx.daemon
    repo_dir = getattr(daemon, "repo_dir", None)
    return build_diary_feed(
        daemon.store, daemon.journal, day_start, "",
        year,
        fort_save_dir=getattr(daemon, "_vg36c_save_dir", None)
        or "",
        state_dir=daemon.state_dir,
        watch_log_path=getattr(daemon, "watch_log", None),
        run_logs_dir=(repo_dir / "logs"
                      if repo_dir is not None else None))


def diary_pending(ctx: ServerContext,
                  handler: BaseHTTPRequestHandler,
                  query: dict[str, list[str]], path: str,
                  body: Optional[dict[str, Any]]) -> None:
    # GET /v1/diary/pending — the diary days the HAL worker
    # owes, oldest first (see diary.pending_diary_days).
    # Read-only: no diary_writer gate — the coordinator may
    # read it while the daemon owns the diary too.
    if ctx.daemon is None:
        _error(handler, 503, "NO_DAEMON",
               "diary needs the daemon")
        return
    now = _now_tick(ctx)
    if now is None:
        _error(handler, 503, "NO_SAMPLES",
               "the Store has never sampled; no diary day exists")
        return
    pending = pending_diary_days(ctx.daemon.store,
                                 ctx.daemon.state_dir, now)
    _json(handler, 200, {
        "current_date": _current_date(now),
        "last_real_entry": last_real_entry_date(
            ctx.daemon.state_dir),
        "pending": pending,
        "count": len(pending),
    })


def diary_feed(ctx: ServerContext, handler: BaseHTTPRequestHandler,
               query: dict[str, list[str]], path: str,
               body: Optional[dict[str, Any]]) -> None:
    # GET /v1/diary/feed?date= — the day's prompt messages
    # (diary_prompt over build_diary_feed), writability, and
    # the gap detail when unwritable. No date means the oldest
    # pending day; no pending day at all is a 200 with date
    # None, so a worker visit ends cleanly instead of erroring.
    if not _require_external(ctx, handler):
        return
    raw_date = (query.get("date", [None]) or [None])[0]
    if raw_date is None:
        now = _now_tick(ctx)
        if now is None:
            _error(handler, 503, "NO_SAMPLES",
                   "the Store has never sampled; no diary day "
                   "exists")
            return
        pending = pending_diary_days(ctx.daemon.store,
                                     ctx.daemon.state_dir, now)
        if not pending:
            _json(handler, 200, {
                "date": None,
                "current_date": _current_date(now),
                "pending": [],
                "writable": False,
                "messages": [],
                "gap_reason": "no pending diary day",
            })
            return
        raw_date = pending[0]["date"]
    checked = _check_date(ctx, handler, raw_date)
    if checked is None:
        return
    year, day_start, _abs_start = checked
    try:
        feed = _build_feed(ctx, day_start, year)
    except Exception as exc:  # noqa: BLE001 - feed failure is a 503
        _log(ctx, "diary_error",
             f"HAL diary feed failed for {raw_date}: {exc}")
        _error(handler, 503, "DIARY_FAILED",
               f"diary feed failed: {exc}")
        return
    writable, why = feed_is_writable(feed)
    summary = feed["summary"]
    _json(handler, 200, {
        "date": summary.get("date"),
        "day_start_tick": day_start,
        "year": year,
        "writable": writable,
        "gap_reason": feed_gap_detail(feed) if not writable else "",
        "messages": diary_prompt(feed),
        "summary": {
            "date": summary.get("date"),
            "date_words": summary.get("date_words"),
            "season": summary.get("season"),
            "fort_name": summary.get("fort_name"),
        },
    })


def diary_entry(ctx: ServerContext, handler: BaseHTTPRequestHandler,
                query: dict[str, list[str]], path: str,
                body: Optional[dict[str, Any]]) -> None:
    # POST /v1/diary/entry — {date, body}: the HAL worker's
    # entry for one ended day. The feed is rebuilt here (the
    # same deterministic build as the feed route, so the
    # validator checks the feed the worker wrote from), a thin
    # feed GAPs (422 DIARY_FEED_THIN), a failed validation
    # GAPs (422 DIARY_ENTRY_REJECTED), and a valid entry is
    # stored with its ledger line. A GAP marker may be
    # replaced by a later real entry; a real entry is never
    # overwritten (409 from _check_date).
    if not _require_external(ctx, handler):
        return
    try:
        date, text = validate_hal_entry_body(body)
    except ValueError as exc:
        _error(handler, 400, "BAD_REQUEST", str(exc))
        return
    checked = _check_date(ctx, handler, date)
    if checked is None:
        return
    year, day_start, _abs_start = checked
    try:
        feed = _build_feed(ctx, day_start, year)
    except Exception as exc:  # noqa: BLE001 - feed failure is a 503
        _log(ctx, "diary_error",
             f"HAL diary feed failed for {date}: {exc}")
        _error(handler, 503, "DIARY_FAILED",
               f"diary feed failed: {exc}")
        return
    writable, why = feed_is_writable(feed)
    if not writable:
        detail = feed_gap_detail(feed)
        try:
            write_gap_marker(ctx.daemon.state_dir,
                             feed["summary"], detail)
        except Exception:  # noqa: BLE001 - the 422 stands either way
            pass
        _log(ctx, "diary_error",
             f"HAL diary entry refused for {date}: {why}")
        _error(handler, 422, "DIARY_FEED_THIN",
               f"diary write failed: {why}",
               {"date": date, "gap": True, "reason": detail})
        return
    try:
        path = store_validated_entry(ctx.daemon.state_dir, feed,
                                     text)
    except ValueError as exc:
        reason = failure_reason(exc, "write")
        try:
            write_failure_marker(ctx.daemon.state_dir,
                                 feed["summary"], reason)
        except Exception:  # noqa: BLE001 - the 422 stands either way
            pass
        # The poster gets the validator's message back, but the
        # text it wrote must survive in the journal too: without it
        # a rejected entry can never be investigated (the day's
        # marker keeps only the first line, and the repo keeps no
        # other copy). Bounded, and never stored as diary prose.
        # rejected_text_note already carries the validator error;
        # naming it here too duplicated it in every journal row.
        _log(ctx, "diary_error",
             f"HAL diary entry for {date} rejected; "
             + rejected_text_note(exc, text))
        _error(handler, 422, "DIARY_ENTRY_REJECTED",
               f"diary entry rejected: {exc}",
               {"date": date, "gap": True, "reason": reason})
        return
    _log(ctx, "diary_entry",
         f"HAL diary entry for {date} ({len(text)} chars)")
    _json(handler, 200, {"ok": True, "date": date,
                         "path": str(path)})


def diary_gap(ctx: ServerContext, handler: BaseHTTPRequestHandler,
              query: dict[str, list[str]], path: str,
              body: Optional[dict[str, Any]]) -> None:
    # POST /v1/diary/gap — {date, reason}: the worker's
    # explicit GAP for a day it cannot write honestly (e.g.
    # the feed route reported it unwritable). Same guards as
    # the entry route: the day must have ended, be inside the
    # sampled range, and hold no real entry. A GAP marker is
    # written (or replaces an earlier marker); a real entry
    # is never overwritten.
    if not _require_external(ctx, handler):
        return
    try:
        date, reason = validate_hal_gap_body(body)
    except ValueError as exc:
        _error(handler, 400, "BAD_REQUEST", str(exc))
        return
    checked = _check_date(ctx, handler, date)
    if checked is None:
        return
    year, day_start, _abs_start = checked
    summary = {"date": date,
               "date_words": date_words(day_start, year),
               "fort_name": ""}
    try:
        path = write_gap_marker(ctx.daemon.state_dir, summary,
                                reason)
    except Exception as exc:  # noqa: BLE001 - the marker is the op
        _error(handler, 503, "DIARY_FAILED",
               f"diary gap failed: {exc}")
        return
    _log(ctx, "diary_error",
         f"HAL diary gap for {date}: {reason}")
    _json(handler, 200, {"ok": True, "date": date, "gap": True,
                         "path": str(path)})

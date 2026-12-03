"""The spectator dashboard: a generated spectator.html in the daemon
state dir, served at GET /v1/spectator.html and openable as a file
(the diary.html / decisions.html pattern).

One self-contained file, no server, no external assets: the fort
header, the latest events and the dwarf list are embedded as JSON
(``</`` escaped, decisions.py), the styling is inline (the diary's
DF palette), and a small script drives the four tabs.

Tabs — Fort (header + attention), Decisions, Events, Dwarfs:

* Decisions IS decisions.html — the same surface, embedded as an
  iframe, not a second list (spectator-gui design section 5.1).
  The dashboard adds tabs around the window; it does not
  reimplement the decision list.
* Events are the daemon's bus window (``_recent_events`` — the same
  source the /v1/events SSE feed replays), newest first, kind
  filter client-side. No server-side search in phase 1.
* Dwarfs list from the tick's already-collected units (the
  poller's lite records — no ``fresh=1``, no extra game read);
  detail on click comes from the Store's latest daily sample via
  ``dwarf_record``, labelled with its sample tick — the sample is
  up to a day old and the page says so, never presents it as now.
  The full wound list comes from the same sample.
* Fort header from ``state_summary`` of the tick's state plus the
  attention list — never from /v1/snapshot (T2d: a snapshot call
  mutates the Store's diff baselines).

Read-only by construction: the page makes NO fetch, NO
EventSource, NO POST — it is a snapshot, refresh to update.
Live polling over HTTP is a follow-up pending Mikey's auth
decision (design section 4.5); nothing here bakes in a token,
and the page never calls a route that needs one. No diary tab:
diary writing is OFF (Mikey's direction), so there is no live
diary to show. No input affordances ever — no click-to-pause,
no click-a-dwarf-to-follow, nothing that sends input to the game.

Regeneration happens in the daemon after each planner tick
(Daemon._refresh_spectator_html), next to the decisions.html
refresh, skipped when no new decision or event landed. The page
carries a freshness stamp and a "refresh to update" line, so a
stale view is always labelled, never silent.
"""
from __future__ import annotations

import html
import json
import time
from pathlib import Path
from typing import Any

from .diary import DF_PALETTE, date_str

#: How many of the newest bus events the page embeds (the bus
#: itself keeps 200; the page caps below that and says so).
SPECTATOR_EVENTS_LIMIT = 100


def spectator_html_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / "spectator.html"


def _event_text(ev: dict[str, Any]) -> str:
    """One plain-words line for a bus event: its data's scalar
    fields as ``k: v`` pairs. Anything structured is dropped,
    never guessed at — the kind + tick carry the event."""
    data = ev.get("data")
    if isinstance(data, dict):
        bits = [f"{k}: {v}" for k, v in data.items()
                if isinstance(v, (str, int, float, bool))]
        return ", ".join(bits)[:200]
    if isinstance(data, str):
        return data[:200]
    return ""


def _normalize_bus_event(ev: dict[str, Any]) -> dict[str, Any]:
    """A bus event (``_recent_events``) into the embedded view:
    kind, severity, tick, text. Malformed entries degrade to a
    bare kind, never a raise."""
    if not isinstance(ev, dict):
        return {"type": "unknown", "severity": "", "tick": None,
                "text": ""}
    return {
        "type": ev.get("type") or "unknown",
        "severity": ev.get("severity") or "",
        "tick": ev.get("tick") if isinstance(ev.get("tick"), int)
        else None,
        "text": _event_text(ev),
    }


def _normalize_journal_event(row: dict[str, Any]) -> dict[str, Any]:
    """A ``journal.recent_events`` row into the same view shape
    (the fallback when the daemon has no bus window yet)."""
    return {
        "type": row.get("kind") or "unknown",
        "severity": "",
        "tick": row.get("tick") if isinstance(row.get("tick"), int)
        else None,
        "text": row.get("detail") or "",
    }


def _citizen_view(daemon: Any,
                  citizen: dict[str, Any]) -> dict[str, Any]:
    """One lite citizen record into the embedded view, plus its
    detail from the Store's latest daily sample (``dwarf_record``
    + the raw wound list) when a sample exists. A citizen with no
    sample yet carries detail None — the page says "no daily
    sample yet", never invents one."""
    from . import attention as attention_mod
    from .dwarves import dwarf_record, stress_words

    job = citizen.get("job")
    if isinstance(job, dict):
        job_text = job.get("type") or ""
    elif isinstance(job, str):
        job_text = job
    else:
        job_text = ""
    stress = citizen.get("stress")
    cat = stress.get("category") if isinstance(stress, dict) \
        else None
    try:
        description = attention_mod.describe_unit(citizen)
    except Exception:  # noqa: BLE001 - a list line, never a raise
        description = ""
    view: dict[str, Any] = {
        "id": citizen.get("id"),
        "name": citizen.get("name") or "",
        "profession": citizen.get("profession") or "",
        "job": job_text,
        "stress_words": stress_words(cat),
        "wound_count": citizen.get("wound_count") or 0,
        "pos": citizen.get("pos")
        if isinstance(citizen.get("pos"), list) else None,
        "description": description,
        "detail": None,
        "detail_tick": None,
        "wounds": [],
    }
    uid = citizen.get("id")
    try:
        store = getattr(daemon, "store", None)
        if store is not None and isinstance(uid, int):
            samples = store.unit_history(uid, limit=1)
            if samples:
                sample = samples[-1]
                view["detail"] = dwarf_record(sample)
                view["detail_tick"] = sample.get("tick")
                wounds = sample.get("wounds")
                view["wounds"] = wounds \
                    if isinstance(wounds, list) else []
    except Exception:  # noqa: BLE001 - no detail, never a raise
        pass
    return view


def collect_spectator_data(daemon: Any,
                           state: dict[str, Any]) -> dict[str, Any]:
    """Gather the dashboard's data from the tick's already-
    collected state and the daemon's caches. No game read: the
    status comes from ``state_summary(state)``, the attention
    from ``build_attention`` on the same state, the events from
    the bus window, the dwarfs from the state's lite citizens
    plus the Store's daily samples. Every section is best-
    effort — a failed section degrades to empty, never a raise,
    so the refresh can never kill the tick."""
    data: dict[str, Any] = {
        "status": None, "attention": [], "events": [],
        "citizens": [],
    }
    try:
        from .planner import state_summary
        data["status"] = state_summary(state)
    except Exception:  # noqa: BLE001 - no header, never a raise
        data["status"] = None
    try:
        from . import attention as attention_mod
        from .slab import find_ghosts
        detector = getattr(getattr(daemon, "poller", None),
                           "detector", None)
        try:
            ghosts = find_ghosts(state) or []
        except Exception:  # noqa: BLE001 - no ghosts is "no item"
            ghosts = []
        if not ghosts:
            cache = getattr(daemon, "_ghosts_cache", None)
            if isinstance(cache, list):
                ghosts = cache
        data["attention"] = attention_mod.build_attention(
            state, detector, ghosts=ghosts)
    except Exception:  # noqa: BLE001 - no strip, never a raise
        data["attention"] = []
    try:
        recent = list(getattr(daemon, "_recent_events", None) or [])
        events = [_normalize_bus_event(e)
                  for e in reversed(recent)]
        if not events and getattr(daemon, "journal", None) \
                is not None:
            events = [_normalize_journal_event(r)
                      for r in daemon.journal.recent_events(
                          limit=SPECTATOR_EVENTS_LIMIT)]
        data["events"] = events[:SPECTATOR_EVENTS_LIMIT]
    except Exception:  # noqa: BLE001 - no events, never a raise
        data["events"] = []
    try:
        citizens = ((state.get("units") or {}).get("citizens")
                    or [])
        data["citizens"] = [
            _citizen_view(daemon, c) for c in citizens
            if isinstance(c, dict)]
    except Exception:  # noqa: BLE001 - no dwarfs, never a raise
        data["citizens"] = []
    return data


def render_spectator_html(data: dict[str, Any],
                          html_path: str | Path,
                          fort_name: str = "") -> Path:
    """Generate spectator.html from collected data (see
    ``collect_spectator_data``). ``data`` is plain dicts — the
    render never touches the daemon, the game, or the journal,
    so tests feed it literals. Returns the html path."""
    html_path = Path(html_path)
    status = data.get("status") if isinstance(
        data.get("status"), dict) else None
    attention = data.get("attention") or []
    events = data.get("events") or []
    citizens = data.get("citizens") or []
    tick = status.get("tick") if status else None
    year = status.get("year") if status else None
    if isinstance(tick, int) and isinstance(year, int):
        date = date_str(tick, year)
    elif isinstance(tick, int):
        date = f"tick {tick}"
    else:
        date = "unknown date"
    generated = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    fort = fort_name or "the fort"
    fresh = f"through tick {tick}" if isinstance(tick, int) \
        else "no ticks yet"
    # Escape "</" after json.dumps (diary.py:3773, decisions.py):
    # the rows are embedded raw inside a script block, so a value
    # containing "</script>" would break out of it.
    payload = json.dumps({
        "status": status, "attention": attention,
        "events": events, "citizens": citizens,
        "generated": generated, "through_tick": tick,
    }).replace("</", "<\\/")
    p = DF_PALETTE
    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Spectator — {html.escape(fort)}</title>
<style>
  :root {{
    --bg: {p['black']}; --panel: #111111; --ink: {p['lightgray']};
    --dim: {p['darkgray']}; --accent: {p['yellow']};
    --border: {p['brown']}; --header: {p['lightgreen']};
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; background: var(--bg); color: var(--ink);
    font-family: "Courier New", ui-monospace, monospace;
    font-size: 15px; line-height: 1.45;
  }}
  .screen {{ max-width: 1100px; margin: 0 auto; padding: 12px; }}
  .bar {{
    border: 2px solid var(--border); padding: 6px 12px;
    display: flex; justify-content: space-between; gap: 12px;
    color: var(--header); background: var(--panel);
    flex-wrap: wrap;
  }}
  .bar b {{ color: var(--accent); }}
  .bar .fresh {{ color: var(--dim); }}
  .fort {{
    border: 2px solid var(--border); background: var(--panel);
    padding: 8px 12px; margin-top: 12px;
  }}
  .fort b {{ color: var(--accent); }}
  .fort .stocks {{ color: var(--ink); }}
  .fort .attn {{ color: {p['lightred']}; margin-top: 4px; }}
  .fort .attn .lbl {{ color: var(--dim); }}
  .tabs {{ margin-top: 12px; }}
  .tabs button {{
    font: inherit; background: var(--panel); color: var(--ink);
    border: 2px solid var(--border); border-bottom: none;
    padding: 4px 14px; margin-right: 4px; cursor: pointer;
  }}
  .tabs button.on {{
    background: {p['blue']}; color: {p['white']};
  }}
  .pane {{
    border: 2px solid var(--border); background: var(--panel);
    padding: 12px 16px; min-height: 70vh; display: none;
  }}
  .pane.on {{ display: block; }}
  .pane h2 {{ margin: 0 0 8px; font-size: 15px; color: var(--accent); }}
  .pane .note {{ color: var(--dim); margin-bottom: 8px; }}
  .pane iframe {{
    width: 100%; height: 75vh; border: 1px solid var(--border);
    background: var(--bg);
  }}
  .filters {{ margin-bottom: 12px; color: var(--dim); }}
  .filters button {{
    font: inherit; background: var(--bg); color: var(--ink);
    border: 1px solid var(--border); padding: 2px 6px;
    margin-right: 6px; cursor: pointer;
  }}
  .filters button.on {{
    background: {p['blue']}; color: {p['white']};
  }}
  .row {{
    border-top: 1px solid var(--border); padding: 8px 0;
  }}
  .row .head {{ color: var(--header); }}
  .row .head b {{ color: var(--accent); }}
  .row .why {{ margin: 4px 0; }}
  .row .why .lbl {{ color: var(--dim); }}
  .row .out {{ color: var(--dim); white-space: pre-wrap; }}
  .dwarf {{
    border-top: 1px solid var(--border); padding: 8px 0;
    cursor: pointer;
  }}
  .dwarf:hover {{ background: #1a1a1a; }}
  .dwarf b {{ color: var(--accent); }}
  .dwarf .dim {{ color: var(--dim); }}
  .detail {{
    border: 1px solid var(--border); padding: 8px 12px;
    margin: 8px 0; background: var(--bg);
  }}
  .detail h3 {{ margin: 0 0 4px; color: var(--accent); font-size: 15px; }}
  .detail .vintage {{ color: var(--dim); }}
  .detail .lbl {{ color: var(--dim); }}
  .empty {{ color: var(--dim); }}
</style>
</head>
<body>
<div class="screen">
  <div class="bar">
    <span>Spectator — <b>{html.escape(fort)}</b></span>
    <span class="fresh">{html.escape(date)} &middot; {html.escape(fresh)} &middot; generated {html.escape(generated)} &middot; refresh to update</span>
  </div>
  <div class="fort" id="fort"></div>
  <div class="tabs">
    <button data-tab="decisions" class="on">Decisions</button>
    <button data-tab="events">Events</button>
    <button data-tab="dwarfs">Dwarfs</button>
    <button data-tab="fort">Fort</button>
  </div>
  <div class="pane on" id="pane-decisions">
    <h2>Decisions</h2>
    <p class="note">Every decision the loop makes, in plain English — the decisions page, shown here. <a href="decisions.html" style="color: var(--accent)">Open it on its own</a>.</p>
    <iframe src="decisions.html" title="Decisions"></iframe>
  </div>
  <div class="pane" id="pane-events">
    <h2>Events</h2>
    <p class="note">Newest first, from the daemon's event feed. Refresh the page for newer events.</p>
    <div class="filters"><span id="event-kinds"></span></div>
    <div id="events"></div>
  </div>
  <div class="pane" id="pane-dwarfs">
    <h2>Dwarfs</h2>
    <p class="note">Click a dwarf for detail. Detail comes from the last daily sample — it can be up to a day old, and the detail pane says when it was taken. It is never presented as now.</p>
    <div id="dwarf-list"></div>
    <div id="dwarf-detail"></div>
  </div>
  <div class="pane" id="pane-fort">
    <h2>Fort</h2>
    <p class="note">The fort header, as of the last refresh. Read-only: this page never talks to the game.</p>
    <div id="fort-detail"></div>
  </div>
</div>
<script>
var DATA = {payload};
var STATUS = DATA.status;
var ATTENTION = DATA.attention || [];
var EVENTS = DATA.events || [];
var CITIZENS = DATA.citizens || [];
var tab = 'decisions';
var eventKind = 'all';
var selectedDwarf = null;
function esc(s) {{
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
          .replace(/>/g, '&gt;');
}}
function showTab(name) {{
  tab = name;
  document.querySelectorAll('.tabs button').forEach(function (b) {{
    b.classList.toggle('on', b.dataset.tab === name);
  }});
  document.querySelectorAll('.pane').forEach(function (p) {{
    p.classList.toggle('on', p.id === 'pane-' + name);
  }});
}}
document.querySelectorAll('.tabs button').forEach(function (b) {{
  b.onclick = function () {{ showTab(b.dataset.tab); }};
}});
function renderFort() {{
  var box = document.getElementById('fort');
  var detail = document.getElementById('fort-detail');
  if (!STATUS) {{
    box.innerHTML = '<b>No fort status yet</b> &mdash; the daemon has not collected a state.';
    detail.innerHTML = '<p class="empty">No fort status yet.</p>';
    return;
  }}
  var paused = STATUS.paused ? 'paused' : 'running';
  var head = '<b>' + paused + '</b> &middot; '
    + esc(STATUS.year) + ' &middot; tick ' + esc(STATUS.tick)
    + ' &middot; ' + esc(STATUS.citizens) + ' citizens'
    + ' &middot; ' + esc(STATUS.hostiles ? STATUS.hostiles.length : 0) + ' hostiles';
  var stocks = '<span class="stocks">drink ' + esc(STATUS.drink)
    + ' &middot; food ' + esc(STATUS.food)
    + ' &middot; wood ' + esc(STATUS.wood)
    + ' &middot; stone ' + esc(STATUS.stone) + '</span>';
  box.innerHTML = head + '<br>' + stocks;
  var attn = '';
  if (ATTENTION.length) {{
    attn = '<div class="attn"><span class="lbl">Needs attention:</span><br>'
      + ATTENTION.map(function (a) {{ return esc(a.text || ''); }}).join('<br>')
      + '</div>';
  }} else {{
    attn = '<div class="attn"><span class="lbl">Nothing needs attention.</span></div>';
  }}
  detail.innerHTML = head + '<br>' + stocks + attn;
}}
function renderEvents() {{
  var kinds = [];
  EVENTS.forEach(function (e) {{
    if (kinds.indexOf(e.type) === -1) kinds.push(e.type);
  }});
  var box = document.getElementById('event-kinds');
  box.innerHTML = '';
  ['all'].concat(kinds).forEach(function (k) {{
    var b = document.createElement('button');
    b.textContent = k;
    if (k === eventKind) b.classList.add('on');
    b.onclick = function () {{ eventKind = k; renderEvents(); }};
    box.appendChild(b);
  }});
  var shown = EVENTS.filter(function (e) {{
    return eventKind === 'all' || e.type === eventKind;
  }});
  var html = '';
  if (!shown.length) {{
    html = '<p class="empty">No events match.</p>';
  }}
  shown.forEach(function (e) {{
    html += '<div class="row">';
    html += '<div class="head"><b>' + esc(e.type) + '</b>'
      + ' &middot; ' + esc(e.severity || '')
      + ' &middot; tick ' + (e.tick === null ? '?' : esc(e.tick)) + '</div>';
    if (e.text) html += '<div class="why">' + esc(e.text) + '</div>';
    html += '</div>';
  }});
  document.getElementById('events').innerHTML = html;
}}
function dwarfLine(c) {{
  var line = '<b>' + esc(c.name || ('dwarf ' + c.id)) + '</b>'
    + ' &middot; ' + esc(c.profession || '')
    + ' &middot; ' + esc(c.job || 'idle');
  if (c.stress_words) line += ' &middot; ' + esc(c.stress_words);
  if (c.wound_count) line += ' &middot; ' + c.wound_count + ' wound(s)';
  return line;
}}
function renderDwarfs() {{
  var box = document.getElementById('dwarf-list');
  if (!CITIZENS.length) {{
    box.innerHTML = '<p class="empty">No citizens in the fort.</p>';
    return;
  }}
  var html = '';
  CITIZENS.forEach(function (c, i) {{
    html += '<div class="dwarf" data-i="' + i + '">' + dwarfLine(c);
    if (c.description) html += '<div class="dim">' + esc(c.description) + '</div>';
    html += '</div>';
  }});
  box.innerHTML = html;
  box.querySelectorAll('.dwarf').forEach(function (el) {{
    el.onclick = function () {{
      selectedDwarf = parseInt(el.dataset.i, 10);
      renderDwarfDetail();
    }};
  }});
}}
function renderDwarfDetail() {{
  var box = document.getElementById('dwarf-detail');
  if (selectedDwarf === null) {{ box.innerHTML = ''; return; }}
  var c = CITIZENS[selectedDwarf];
  var html = '<div class="detail">';
  html += '<h3>' + esc(c.name || ('dwarf ' + c.id)) + '</h3>';
  if (!c.detail) {{
    html += '<p class="empty">No daily sample yet for this dwarf — detail appears after the next daily sample.</p>';
  }} else {{
    var d = c.detail;
    html += '<div class="vintage">Detail from the daily sample at tick '
      + esc(c.detail_tick) + ' — up to a day old, not live.</div>';
    html += '<div><span class="lbl">profession: </span>' + esc(d.profession || '') + '</div>';
    html += '<div><span class="lbl">mood: </span>' + esc(d.mood || 'none')
      + ' &middot; <span class="lbl">stress: </span>' + esc((d.stress || {{}}).words || '')
      + '</div>';
    html += '<div><span class="lbl">job: </span>' + esc(d.job || '') + '</div>';
    if (d.needs && d.needs.length) {{
      html += '<div><span class="lbl">most unmet needs: </span>'
        + d.needs.map(function (n) {{ return esc(n.need) + ' (focus ' + esc(n.focus) + ')'; }}).join(', ')
        + '</div>';
    }}
    if (c.wounds && c.wounds.length) {{
      html += '<div><span class="lbl">wounds: </span>'
        + c.wounds.map(function (w) {{ return esc(JSON.stringify(w)); }}).join('; ')
        + '</div>';
    }} else if (d.wounds) {{
      html += '<div><span class="lbl">wounds: </span>' + esc(d.wounds) + '</div>';
    }}
    if (d.emotions && d.emotions.length) {{
      html += '<div><span class="lbl">recent feelings: </span>'
        + d.emotions.map(function (e) {{
            return esc(e.type || '') + (e.thought ? ' — ' + esc(e.thought) : '');
          }}).join('; ')
        + '</div>';
    }}
    if (d.relations && d.relations.length) {{
      html += '<div><span class="lbl">relations: </span>'
        + d.relations.map(function (r) {{
            return esc(r.name || '') + ' (' + esc(r.type || '') + ')'
              + (r.new_today ? ' — new today' : '');
          }}).join('; ')
        + '</div>';
    }}
    if (d.social && d.social.length) {{
      html += '<div><span class="lbl">social ties: </span>'
        + d.social.map(function (s) {{
            return esc(s.name || '') + (s.label ? ' (' + esc(s.label) + ')' : '')
              + (s.new_today ? ' — new today' : '');
          }}).join('; ')
        + '</div>';
    }}
    if (d.traits && d.traits.length) {{
      html += '<div><span class="lbl">traits: </span>'
        + d.traits.map(function (t) {{ return esc(t.facet || '') + ' ' + esc(t.words || ''); }}).join(', ')
        + '</div>';
    }}
    if (d.skills && d.skills.length) {{
      html += '<div><span class="lbl">skills: </span>'
        + d.skills.map(function (s) {{ return esc(s.skill) + ' ' + esc(s.rating); }}).join(', ')
        + '</div>';
    }}
    if (d.goal) html += '<div><span class="lbl">goal: </span>' + esc(d.goal) + '</div>';
  }}
  html += '</div>';
  box.innerHTML = html;
}}
renderFort();
renderEvents();
renderDwarfs();
</script>
</body>
</html>
"""
    html_path.write_text(html_doc)
    return html_path

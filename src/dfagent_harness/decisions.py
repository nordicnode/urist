"""The decisions window: a generated decisions.html in the daemon
state dir, served at GET /v1/decisions.html and openable as a file
(decision-log step 3, design section 2.1 option (a)).

One self-contained file, no server, no external assets — the same
shape as diary.render_html: the latest 500 decisions are embedded
as JSON (``</`` escaped), the styling is inline (the diary's DF
palette), and a small script drives the navigation (by day, by
domain, by outcome, text search, pending view, jump-to-latest).

Every row carries its own decider label from the journal —
"rule", "llm:deepseek-v4-flash", "llm:qwen4-35b-a3b", or a
historical label ("llm:qwen3.6-35b",
"llm:deepseek-v4.1-flash-1017") (LLM live play, step 2) — so the
chain per tick. A live row must never say the LLM decided when
the rule engine did (design Rule 0): the label comes from the
row, never from the flag. A row with no recorded reason reads
"no reason given" — the window never generates a reason
(design section 4.4).
A pass reads "reported ok" — verification did not contradict it —
never "verified passed" (design section 1.2). The window is
read-only: it reads journal.db, never writes decisions.

Regeneration happens in the daemon after each planner tick's
journal flush (Daemon._refresh_decisions_html), skipped when no
new decision landed. The page carries a freshness stamp and a
"showing latest 500 of N" line, so a stale or truncated view is
always labelled, never silent.
"""
from __future__ import annotations

import html
import json
import time
from pathlib import Path
from typing import Any

from .diary import DF_PALETTE, date_str

#: How many of the newest decisions the page embeds (design
#: section 2.3). Decisions are ~100x denser than diary days, so
#: unlike the diary the page caps — and says so on the page.
DECISIONS_LIMIT = 500

#: The decider label for rows that carry none (a journal
#: predating the decider column, or a test double without it).
#: Those rows were rule ticks — the model never decided before
#: the column existed.
DECIDER_LABEL = "rule planner"

#: Statuses that mean "wanted to do it, hasn't" — the pending view
#: (design section 2.3) and the throughput design's pending queue.
PENDING_STATUSES = ("deferred", "blocked", "backoff")


def decisions_html_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / "decisions.html"


def _outcome(row: dict[str, Any]) -> str:
    """The filterable outcome of one journal row. A deferred /
    blocked / backoff / logged decision is that status, whatever
    ``ok`` says (those rows carry ok NULL); an executed row is
    "ok" / "failed" from ``ok``; anything else is "unknown" —
    never a guessed verdict."""
    status = row.get("status")
    if status in PENDING_STATUSES or status == "logged":
        return str(status)
    ok = row.get("ok")
    if ok == 1 or ok is True:
        return "ok"
    if ok == 0 or ok is False:
        return "failed"
    return "unknown"


def _row_view(row: dict[str, Any]) -> dict[str, Any]:
    """Normalise one journal row into the embedded view dict. The
    only transformations are labelling, never invention: a missing
    reason reads "no reason given", a missing status reads "not
    recorded", a missing date reads "tick N" / "unknown date"."""
    tick = row.get("tick")
    year = row.get("year")
    if isinstance(tick, int) and isinstance(year, int):
        date = date_str(tick, year)
    elif isinstance(tick, int):
        date = f"tick {tick}"
    else:
        date = "unknown date"
    reason = row.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        reason = "no reason given"
    status = row.get("status")
    if not isinstance(status, str) or not status:
        status = "not recorded"
    kwargs = row.get("kwargs")
    if not isinstance(kwargs, dict):
        kwargs = None
    took_ms = row.get("took_ms")
    if not isinstance(took_ms, int):
        took_ms = None
    # LLM live play (step 2): the row's own decider — "rule",
    # "llm:deepseek-v4-flash", "llm:qwen4-35b-a3b", or a
    # historical label — so
    # the window shows the provider chain per tick. Rows from a
    # journal predating the column (or a test double without it)
    # read the old constant: they were rule ticks.
    decider = row.get("decider")
    if not isinstance(decider, str) or not decider:
        decider = DECIDER_LABEL
    fallback_reason = row.get("fallback_reason")
    if (not isinstance(fallback_reason, str)
            or not fallback_reason):
        fallback_reason = None
    return {
        "id": row.get("id"),
        "date": date,
        "tick": tick if isinstance(tick, int) else None,
        "decider": decider,
        "fallback_reason": fallback_reason,
        "priority": row.get("priority"),
        "domain": row.get("domain"),
        "decision": row.get("decision"),
        "reason": reason,
        "action": row.get("action"),
        "kwargs": kwargs,
        "status": status,
        "outcome": _outcome(row),
        "result": row.get("result"),
        "took_ms": took_ms,
    }


def render_decisions_html(journal: Any, html_path: str | Path,
                          fort_name: str = "") -> Path:
    """Generate decisions.html from the journal. ``journal`` is
    any object with recent_decisions(limit) and decision_total()
    (the Journal, or a test double). Returns the html path."""
    html_path = Path(html_path)
    rows = journal.recent_decisions(limit=DECISIONS_LIMIT)
    total = journal.decision_total()
    views = [_row_view(r) for r in rows]
    ticks = [v["tick"] for v in views if v["tick"] is not None]
    through_tick = max(ticks) if ticks else None
    generated = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    fort = fort_name or "the fort"
    if total > len(views):
        showing = (f"showing latest {len(views)} of {total}")
    else:
        showing = f"showing all {total}"
    fresh = f"through tick {through_tick}" if through_tick is not None \
        else "no ticks yet"
    # Escape "</" after json.dumps (diary.py:3773, external review
    # Table 6 row 5): the rows are embedded raw inside a script
    # block, so a reason containing "</script>" broke out of it.
    # "<\/" is the same string in a JS string literal but does not
    # close the script element in HTML parsing.
    data = json.dumps({
        "decisions": views, "total": total, "limit": DECISIONS_LIMIT,
        "generated": generated, "through_tick": through_tick,
    }).replace("</", "<\\/")
    p = DF_PALETTE
    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Decisions of {html.escape(fort)}</title>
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
  .bar a {{ color: var(--accent); text-decoration: none; }}
  .bar a:hover {{ text-decoration: underline; }}
  .bar .fresh {{ color: var(--dim); }}
  .cols {{ display: flex; gap: 12px; margin-top: 12px; }}
  .index {{
    flex: 0 0 220px; border: 2px solid var(--border);
    background: var(--panel); padding: 8px; max-height: 70vh;
    overflow-y: auto;
  }}
  .index h2 {{ margin: 0 0 8px; font-size: 15px; color: var(--accent); }}
  .index a {{
    display: block; color: var(--ink); text-decoration: none;
    padding: 2px 4px; white-space: nowrap;
  }}
  .index a:hover, .index a.active {{
    background: {p['blue']}; color: {p['white']};
  }}
  .reader {{
    flex: 1; border: 2px solid var(--border);
    background: var(--panel); padding: 12px 16px; min-height: 70vh;
  }}
  .filters {{ margin-bottom: 12px; color: var(--dim); }}
  .filters button, .filters select, .filters input {{
    font: inherit; background: var(--bg); color: var(--ink);
    border: 1px solid var(--border); padding: 2px 6px;
    margin-right: 6px;
  }}
  .filters button.on {{
    background: {p['blue']}; color: {p['white']};
  }}
  .filters input {{ width: 220px; }}
  .row {{
    border-top: 1px solid var(--border); padding: 8px 0;
  }}
  .row .head {{ color: var(--header); }}
  .row .head b {{ color: var(--accent); }}
  .row .why {{ margin: 4px 0; }}
  .row .why .lbl {{ color: var(--dim); }}
  .row .out {{ color: var(--dim); white-space: pre-wrap; }}
  .row .params {{ color: var(--dim); }}
  .row .decider {{ color: {p['lightcyan']}; }}
  .nav {{ margin-top: 16px; color: var(--dim); }}
  .nav a {{ color: var(--accent); text-decoration: none; margin-right: 16px; }}
  .nav a:hover {{ text-decoration: underline; }}
  .empty {{ color: var(--dim); }}
</style>
</head>
<body>
<div class="screen">
  <div class="bar">
    <span>Decisions of <b>{html.escape(fort)}</b></span>
    <span class="fresh">{html.escape(showing)} &middot; {html.escape(fresh)} &middot; generated {html.escape(generated)}</span>
    <span><a href="diary.html">Diary</a> &middot; <a href="#" id="jump-latest">latest</a></span>
  </div>
  <div class="cols">
    <div class="index"><h2>Days</h2><div id="index"></div></div>
    <div class="reader">
      <div class="filters">
        <span id="domain-chips"></span>
        <select id="outcome" title="outcome">
          <option value="all">all outcomes</option>
          <option value="ok">ok</option>
          <option value="failed">failed</option>
          <option value="deferred">deferred</option>
          <option value="blocked">blocked</option>
          <option value="backoff">backoff</option>
          <option value="logged">logged</option>
          <option value="unknown">unknown</option>
        </select>
        <button id="pending" title="what the harness wanted to do but hasn't">pending</button>
        <input id="search" type="text" placeholder="search decision / reason / result">
      </div>
      <div id="shown"></div>
      <div id="rows"></div>
      <div class="nav">
        <a href="#" id="prev">&lt; prev day</a>
        <a href="#" id="next">next day &gt;</a>
        <a href="#" id="latest">jump to latest</a>
      </div>
    </div>
  </div>
</div>
<script>
var DATA = {data};
var DECISIONS = DATA.decisions;
var DOMAINS = ['threat', 'needs', 'nobles', 'production', 'expansion'];
var state = {{day: null, domain: 'all', outcome: 'all', query: '', pending: false}};
// Days in the embedded rows, newest first (the rows arrive
// newest-first, so first appearance is the latest day).
var DAYS = [];
DECISIONS.forEach(function (d) {{
  if (DAYS.indexOf(d.date) === -1) DAYS.push(d.date);
}});
function esc(s) {{
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
          .replace(/>/g, '&gt;');
}}
function matches(d) {{
  if (state.pending) {{
    if (['deferred', 'blocked', 'backoff'].indexOf(d.outcome) === -1) return false;
  }} else if (state.day !== null && d.date !== DAYS[state.day]) {{
    return false;
  }}
  if (state.domain !== 'all' && d.domain !== state.domain) return false;
  if (state.outcome !== 'all' && d.outcome !== state.outcome) return false;
  if (state.query) {{
    var hay = [d.decision, d.reason, d.result].join(' ').toLowerCase();
    if (hay.indexOf(state.query) === -1) return false;
  }}
  return true;
}}
function outcomeLabel(d) {{
  // A pass is "reported ok" — verification did not contradict it
  // (design section 1.2).
  if (d.outcome === 'ok') return 'reported ok';
  if (d.outcome === 'failed') return 'failed';
  if (d.outcome === 'unknown') return 'outcome unknown';
  return d.outcome;
}}
function render() {{
  var shown = DECISIONS.filter(matches);
  document.getElementById('shown').textContent =
    shown.length + ' shown of ' + DECISIONS.length + ' embedded'
    + (DATA.total > DECISIONS.length
       ? ' (' + DATA.total + ' in the journal)' : '');
  var html = '';
  if (!shown.length) {{
    html = '<p class="empty">No decisions match these filters.</p>';
  }}
  shown.forEach(function (d) {{
    html += '<div class="row">';
    html += '<div class="head">' + esc(d.date)
      + ' &middot; tick ' + (d.tick === null ? '?' : d.tick)
      + ' &middot; <b>P' + esc(d.priority) + '</b> '
      + esc(d.domain) + ' &middot; ' + esc(d.status)
      + ' &middot; ' + esc(outcomeLabel(d)) + '</div>';
    html += '<div><b>' + esc(d.decision) + '</b>'
      + ' <span class="decider">(' + esc(d.decider) + ')</span></div>';
    html += '<div class="why"><span class="lbl">why: </span>'
      + esc(d.reason) + '</div>';
    html += '<div class="params">' + esc(d.action);
    if (d.kwargs) html += ' ' + esc(JSON.stringify(d.kwargs));
    if (d.took_ms !== null) html += ' &middot; ' + d.took_ms + 'ms';
    html += '</div>';
    if (d.result) html += '<div class="out">' + esc(d.result) + '</div>';
    html += '</div>';
  }});
  document.getElementById('rows').innerHTML = html;
  var links = document.querySelectorAll('#index a');
  links.forEach(function (a, j) {{
    a.classList.toggle('active', !state.pending && state.day === j);
  }});
  document.getElementById('pending').classList.toggle('on', state.pending);
  var chips = document.querySelectorAll('#domain-chips button');
  chips.forEach(function (b) {{
    b.classList.toggle('on', b.dataset.domain === state.domain);
  }});
}}
function buildIndex() {{
  var box = document.getElementById('index');
  box.innerHTML = '';
  DAYS.forEach(function (day, i) {{
    var rows = DECISIONS.filter(function (d) {{ return d.date === day; }});
    var failed = rows.filter(function (d) {{ return d.outcome === 'failed'; }}).length;
    var a = document.createElement('a');
    a.href = '#';
    a.textContent = day + ' (' + rows.length
      + (failed ? ', ' + failed + ' failed' : '') + ')';
    a.onclick = function (ev) {{
      ev.preventDefault();
      state.pending = false; state.day = i; render();
    }};
    box.appendChild(a);
  }});
}}
function buildChips() {{
  var box = document.getElementById('domain-chips');
  ['all'].concat(DOMAINS).forEach(function (dom) {{
    var b = document.createElement('button');
    b.textContent = dom;
    b.dataset.domain = dom;
    b.onclick = function () {{ state.domain = dom; render(); }};
    box.appendChild(b);
  }});
}}
function jumpLatest() {{
  state.pending = false; state.domain = 'all'; state.outcome = 'all';
  state.query = '';
  document.getElementById('search').value = '';
  document.getElementById('outcome').value = 'all';
  state.day = 0; render();
}}
document.getElementById('outcome').onchange = function (ev) {{
  state.outcome = ev.target.value; render();
}};
document.getElementById('pending').onclick = function () {{
  state.pending = !state.pending; render();
}};
document.getElementById('search').oninput = function (ev) {{
  state.query = ev.target.value.trim().toLowerCase(); render();
}};
document.getElementById('prev').onclick = function (ev) {{
  ev.preventDefault();
  if (state.day === null) state.day = 0;
  if (state.day < DAYS.length - 1) state.day++;
  state.pending = false; render();
}};
document.getElementById('next').onclick = function (ev) {{
  ev.preventDefault();
  if (state.day === null) state.day = 0;
  if (state.day > 0) state.day--;
  state.pending = false; render();
}};
document.getElementById('latest').onclick = function (ev) {{
  ev.preventDefault(); jumpLatest();
}};
document.getElementById('jump-latest').onclick = function (ev) {{
  ev.preventDefault(); jumpLatest();
}};
buildChips();
buildIndex();
if (!DECISIONS.length) {{
  document.getElementById('rows').innerHTML =
    '<p class="empty">No decisions yet &mdash; the fort has not decided anything.</p>';
  document.getElementById('shown').textContent = '';
}} else {{
  state.day = 0;
  render();
}}
</script>
</body>
</html>
"""
    html_path.write_text(html_doc)
    return html_path

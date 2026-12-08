# wiki-export-dependency — proof

Item: HANDOVER gap register R3-P1-2, "live wiki shells out to an
external export".

## Verdict: partially handled before; absence is now honest everywhere

Already handled before this track: a wholly missing export
(`dfq.py` absent) raised RuntimeError in `wiki_search`/`wiki_page`
and the daemon route answered 503 `WIKI_UNAVAILABLE` naming the
path and `DFH_WIKI_DIR`. That behaviour is unchanged.

Not handled before (all reproduced in `before.txt` against the
real export / mocked spawn, no live game touched):

1. **Missing venv python** (dfq.py present, `venv/bin/python`
   absent — the fresh-machine hybrid case, and hybrid is the
   route/MCP default): `FileNotFoundError` escaped the route's
   503 handler as **502 RPC_ERROR "handler failed at the
   transport"**, and crashed the briefing prefetch.
2. **Timeout**: `subprocess.TimeoutExpired` escaped the same way
   (route 502, prefetch crash). Bounded (120 s / 60 s), so no
   infinite hang, but unnamed.
3. **Malformed output** rc 0 (`[]`, `{"query": ...}`,
   `{"results": "nope"}`): passed through as a "result", crashed
   prefetch with `AttributeError`, or returned a string as the
   results list. Empty page text rc 0 returned an empty page.
4. **Briefing path silent + cache-poisoned**: `prefetch_for_event`
   swallowed RuntimeError into `[]`; `briefings.brief_for` cached
   that `[]` per kind for the daemon's whole life — after the
   export came back the briefing still showed no wiki refs, with
   no verdict anywhere. Indistinguishable from "no relevant page".
5. **`title` mode never worked against the real export**: the
   harness passed `--limit/--json`; real `dfq.py title` takes
   neither (argparse exit 2 → 503). The repo fixture accepted the
   flags and returned search JSON, hiding it (fixture ≠ reality).

## Map (where lookup is invoked, what it needs)

- `src/dfagent_harness/wiki.py` — the only shell-out site.
  `WIKI_DIR` = `$DFH_WIKI_DIR` or `~/workspace/df-wiki-export`
  (read at import); needs `dfq.py` + `df-wiki-index.db` (all
  modes), `df-wiki-vec.db` + `venv/bin/python` with fastembed
  (semantic/hybrid), system `python3` (search/title/page).
  The markdown export dir itself is not read at runtime — page
  text comes from the FTS index's docs table.
- Daemon route: `server/routes_wiki.py` (`GET /v1/wiki`,
  `GET /v1/wiki/<slug>`, registered in `server/handler.py`),
  RuntimeError → 503 `WIKI_UNAVAILABLE`, ValueError → 400.
- MCP tool: `mcp/tools.py::_wiki_search` → daemon route; daemon
  errors surface as tool errors with code+message.
- Briefings/attention: `briefings.brief_for` →
  `wiki.prefetch_for_event` (FTS search); assembler renders refs.
  `attention._briefing_for` already degrades a briefing failure
  to no briefing, so attention never breaks.
- Catalog advertises the route to the model (`catalog.py` wiki
  entry). No planner call site.
- On his machine / a fresh clone the export is simply absent
  unless built and `DFH_WIKI_DIR` set before daemon start; that
  is now documented in `docs/SETUP.md` ("Wiki export").

## Fix (smallest correct; no vendoring, no fake fallback)

- `wiki.WikiUnavailableError(RuntimeError)`; every failure path
  raises it with the missing piece named: missing dfq.py (search
  and page now share the full message), missing venv python
  (named up front, says `mode=search` works without it), spawn
  `OSError`, timeout, nonzero dfq exit (stderr **tail** — a
  corrupt index's `sqlite3.DatabaseError` is the last line),
  unparsable JSON, wrongly-shaped JSON (non-dict / results not a
  list of dicts), empty page text. Empty `results` now only
  means the wiki answered and nothing matched.
- `title` mode parses real dfq.py plain lines
  (`Alcohol  [alcohol]  (2,913 words)`; `No page titled "...".`
  rc 0 → empty results) into the same `{query, results}` shape.
  Fixture `tests/fixtures/wiki/dfq.py` title mode corrected to
  the real CLI shape (and page header spacing).
- `prefetch_for_event` propagates `WikiUnavailableError`
  (unmapped kind / no match still `[]`); `briefings.brief_for`
  catches it, stamps `wiki: []` + `wiki_unavailable: <verdict>`,
  caches the failure for 300 s (bounds dfq respawns, heals
  without restart once the export appears), never caches it as
  an empty success. Assembler renders one short
  `Wiki: unavailable — ... do not guess DF mechanics from memory`
  line; full verdict rides on the briefing dict.
- No bundled fallback wired: the only repo corpus is the 14-page
  condensed test fixture — serving it as the wiki would be
  dressing a stub up as the real thing. FTS `mode=search` is the
  real degraded path when only venv/vector index are absent, and
  the error says so.

## Proof

- `before.txt` — pre-fix reproduction: present search OK, title
  exit-2 failure, missing dfq named 503, missing venv
  FileNotFoundError → route 502, timeout/malformed escapes,
  prefetch silent `[]`, briefing cache poisoning.
- `after.txt` — same matrix post-fix: present search/title/page
  against the **real** export unchanged (alcohol top hit; title
  returns alcohol + alcohol-plant-stockpile; no-match title
  empty results), every absence/malformation a named
  `WikiUnavailableError`, route 503 `WIKI_UNAVAILABLE` for
  missing export and missing venv (was 502), route 200 present,
  briefing verdict + heal after TTL expiry with real refs
  (still/brewer/alcohol). Missing-index and corrupt-index cases
  ran against my own scratch copies of the real `dfq.py`
  (copied, never the real export moved/renamed); copies removed.
- Tests: `tests/test_wiki.py` new `TestWikiUnavailable` +
  `TestWikiRouteOffline` + title-mode test (missing export,
  missing venv, timeout, missing/malformed index shapes grounded
  in real dfq stderr, malformed output table, briefing
  verdict/recovery, assembler line, offline route 503/200 —
  in-process server on port 0, no game).
- Scratch stack: **none started** (no DF, no daemon; wiki route
  has no game read, proved in-process + against the real index).
  Teardown: N/A, rc — (nothing to tear down). Live S2 untouched;
  real wiki export untouched (read-only queries + copies).
- Full offline suite (exact AGENTS.md invocation) and ruff:
  see commit message / track report.

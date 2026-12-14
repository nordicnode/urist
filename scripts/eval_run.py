"""Benchmark suite runner (docs/EVALUATION.md Phase 3).

Runs a tier of the evaluation suite: a fixed scenario set, fixed
run lengths, fixed budgets, one model at a time. Records validity,
reruns infrastructure failures without counting them, and computes
the median, interquartile range, survival rate, and efficiency
numbers.

Usage:
  .venv/bin/python scripts/eval_run.py plan --tier day
  .venv/bin/python scripts/eval_run.py replay --tier day --model deepseek-v4.1-flash --logs logs/m1-....jsonl logs/m1-....jsonl [--record] [--db PATH]
  .venv/bin/python scripts/eval_run.py run --tier day --model deepseek-v4.1-flash --allow-live
      [--daemon-url URL] [--token-path PATH] [--state-dir DIR]

Replay/run/baselines score with the Store and the daemon events
journal (world.db + events.jsonl from the daemon state dir, or
--store/--events): without them lives/needs fall back to the run
log and the manifest evidence says so (GLM P4). A replay of an
old log against the live store is only valid while that store
still holds the run's timeline — the daemon wipes it on reload.
  .venv/bin/python scripts/eval_run.py leaderboard [--db PATH] [--out docs/LEADERBOARD.md]
  .venv/bin/python scripts/eval_run.py baselines --kind noop

Live runs are scheduled by the main chat: the live fort is
serialized and only one track drives it at a time, only after the
diary commit lands. `run` refuses without --allow-live.

Tiers (EVALUATION.md): day = 1 in-game day, 10 repeats on the
anchor; season = 84 days, 6 scenarios x 1; year = 336 days,
6 x 1; two-year = 672 days, 6 x 2 = 12 runs (the headline).
Wall-clock estimate: 97 s per in-game day, measured on the
verified 1-day run (log m1-20261127-071025.jsonl, 07:10:26 to
07:12:03). It will get worse as forts grow; the runner measures
and reports actual wall time per run.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import evaluation as ev  # noqa: E402
from dfagent_harness import year_tier as yt  # noqa: E402
from dfagent_harness.freepi import DEFAULT_MODEL as FREEPI_MODEL  # noqa: E402
from dfagent_harness.freeinference import (  # noqa: E402
    DEFAULT_MODEL as FREEINFERENCE_MODEL)
from dfagent_harness.scoring import (  # noqa: E402
    Leaderboard, default_scores_db_path)
from dfagent_harness.store import Store, default_world_db_path  # noqa: E402

HARNESS = Path(__file__).resolve().parent.parent
# In a worktree there is no .venv (it lives in the main checkout);
# fall back to the interpreter running this script, which the
# operator already chose (main .venv). A hardcoded worktree .venv
# made every worktree benchmark die at driver spawn.
_VENV = HARNESS / ".venv" / "bin" / "python"
VENV_PYTHON = _VENV if _VENV.exists() else Path(sys.executable)

# The supervisor owns the main DF: the runner never kills DF
# behind its back (observed 2026-11-28: a direct reload_fort.py
# kill made run_df relaunch the pinned save while the daemon was
# down, and both baselines failed). The anchor reload is a
# request the supervisor consumes once (see run_df.py).
REQUEST_FILE = (Path.home() / ".config"
                / "df-agent-harness-scratch-s2" / "reload-request")
# The live S2 daemon (2026-12-04): HTTP 8766, token in the S2
# state dir. The old 8765 default is dead — nothing the harness
# runs listens there anymore. A bare invocation targets LIVE;
# point at scratch with --daemon-url / --token-path / --state-dir
# (see resolve_target). TOKEN_FILE keeps its name: the tests
# patch eval_run.TOKEN_FILE.
TOKEN_FILE = (Path.home() / ".config"
              / "df-agent-harness-scratch-s2" / "token")
DAEMON_URL = "http://127.0.0.1:8766"
ANCHOR_SAVE = "region2-00125-04-01"
CLEAN_BASE = HARNESS / "saves-clean" / "region2-00125-04-01-clean"
ANCHOR_DIR = (HARNESS / "third_party" / "df_47_05" / "data"
              / "save" / ANCHOR_SAVE)

# Measured wall clock per in-game day, model-driven: 152.7 s on
# the 7-day S0 pilot (proof/year-tier-scoping/SCOPE.md, 2026-12-06;
# the older 97 s came from one 1-day run and understates longer
# tiers by ~60%). Estimates only; actuals are reported per run.
SECONDS_PER_DAY = 152.7

TIERS: dict[str, dict[str, object]] = {
    "day": {"days": 1, "scenarios": ["S0"], "repeats": 10,
            "purpose": "smoke and regression; tight confidence"},
    "season": {"days": 84, "scenarios": ["S0", "S1", "S2", "S3",
                                         "S4", "S5"], "repeats": 1,
               "purpose": "brewing, farming, first caravan cycle"},
    "year": {"days": 336, "scenarios": ["S0", "S1", "S2", "S3",
                                        "S4", "S5"], "repeats": 1,
             "purpose": "migrants, first siege season, winter"},
    "two-year": {"days": 672, "scenarios": ["S0", "S1", "S2", "S3",
                                            "S4", "S5"], "repeats": 2,
                 "purpose": "the benchmark headline; dkta parity"},
}


def resolve_target(args) -> tuple[str, Path]:
    """(daemon URL, token path) for a run: explicit flags win;
    --state-dir derives the token (DIR/token); otherwise the live
    defaults (8766 + the S2 state-dir token). An explicit
    --token-path beats --state-dir when both are given. Tolerates
    arg namespaces without the new attributes (tests build them
    by hand).

    Mirrors m1_driver.resolve_target. There is no shared home
    for it: the only copy lives in scripts/m1_driver.py, a
    script, not an importable module — importing it here would
    execute its heavy top level. A second small copy in the
    other runner that needs it is the checked, deliberate shape.
    """
    url = getattr(args, "daemon_url", None) or DAEMON_URL
    token = getattr(args, "token_path", None)
    state_dir = getattr(args, "state_dir", None)
    if token:
        token_path = Path(token)
    elif state_dir:
        token_path = Path(state_dir) / "token"
    else:
        token_path = TOKEN_FILE
    return url, token_path


def is_live_target(url: str, token_path: Path) -> bool:
    """True only for the live S2 daemon (8766 + its token). Any
    other target is a scratch stack the operator brought up; the
    runner must never reload it through the live supervisor."""
    return url == DAEMON_URL and Path(token_path) == TOKEN_FILE


def _harness_commit() -> str | None:
    return ev.current_harness_commit()


def _resolve_store(path: str | None,
                   state_dir: str | None = None) -> Store | None:
    """Open the Store for scoring (explicit --store, else the
    daemon state dir's world.db). None when there is no store
    file: the manifest builders then fall back to the run log
    (scoring.compute_score) and the manifest evidence says so.
    A store file that exists but holds no rows in a run's window
    is still passed through — compute_score records the lack of
    coverage rather than this layer guessing. Callers close the
    returned Store."""
    if path:
        store_path = Path(path)
    elif state_dir:
        # A scratch-targeted run scores against ITS state dir,
        # never the live fort's store.
        store_path = Path(state_dir) / "world.db"
    else:
        store_path = default_world_db_path()
    if not store_path.exists():
        print(f"store: no world.db at {store_path}; deaths come "
              "from the run log alone", file=sys.stderr)
        return None
    return Store(store_path)


def _resolve_events(path: str | None,
                    state_dir: str | None = None) -> str | None:
    """Events journal path (explicit --events, else the daemon
    state dir's events.jsonl). None when the file is absent:
    threats then come from the log's snapshots only."""
    if path:
        events_path = Path(path)
    elif state_dir:
        events_path = Path(state_dir) / "events.jsonl"
    else:
        events_path = (Path.home() / ".config"
                       / "df-agent-harness-scratch-s2"
                       / "events.jsonl")
    if not events_path.exists():
        print(f"events: no events.jsonl at {events_path}; threats "
              "come from the log's snapshots only", file=sys.stderr)
        return None
    return str(events_path)


def _matrix(tier: str) -> list[tuple[str, int]]:
    spec = TIERS[tier]
    return [(s, r) for s in spec["scenarios"]
            for r in range(1, spec["repeats"] + 1)]


def _estimate_hours(tier: str) -> float:
    spec = TIERS[tier]
    runs = len(spec["scenarios"]) * spec["repeats"]
    return runs * spec["days"] * SECONDS_PER_DAY / 3600.0


def _build_manifest(log_path, scenario_id, tier, repeat, commit,
                    store=None, events_path=None, model=None):
    """Build the run manifest, dispatching on tier: the year tier
    builds the year manifest (base manifest + ``year`` block) via
    year_tier; every other tier uses evaluation.build_manifest.
    The Store and events journal are passed through (GLM P4:
    without them every manifest reported lives=100/deaths=0 by
    construction). Raises ValueError from score_year_run when the
    log is not a year run (days_planned != 336)."""
    if tier == "year":
        return yt.build_year_manifest(
            log_path, scenario_id=scenario_id, repeat=repeat,
            harness_commit=commit, store=store,
            events_path=events_path, model=model)
    return ev.build_manifest(
        log_path, scenario_id=scenario_id, tier=tier,
        repeat=repeat, harness_commit=commit, store=store,
        events_path=events_path, model=model)


def _write_manifest(log_path, scenario_id, tier, repeat, commit,
                    store=None, events_path=None, model=None):
    """Write the manifest next to the log; returns its path. Year
    manifests are <log>.year-manifest.json."""
    if tier == "year":
        return yt.write_year_manifest(
            log_path, scenario_id=scenario_id, repeat=repeat,
            harness_commit=commit, store=store,
            events_path=events_path, model=model)
    return ev.write_manifest(
        log_path, scenario_id=scenario_id, tier=tier,
        repeat=repeat, harness_commit=commit, store=store,
        events_path=events_path, model=model)


def cmd_plan(args) -> int:
    registry = ev.load_scenarios()
    by_id = {s["id"]: s for s in registry["scenarios"]}
    print(f"tier: {args.tier} — {TIERS[args.tier]['purpose']}")
    print(f"days per run: {TIERS[args.tier]['days']}")
    print(f"runs: {len(_matrix(args.tier))} "
          f"({len(TIERS[args.tier]['scenarios'])} scenarios x "
          f"{TIERS[args.tier]['repeats']} repeat(s))")
    print(f"estimated wall clock: {_estimate_hours(args.tier):.1f} h "
          f"serial (at {SECONDS_PER_DAY:.0f} s/day, measured; grows "
          "as forts grow)")
    print("scenarios:")
    for sid in TIERS[args.tier]["scenarios"]:
        s = by_id[sid]
        status = ("VERIFIED" if s.get("verified")
                  else "UNVERIFIED — generate live twice first")
        print(f"  {sid} {s['name']}: {status}")
    print("fixed: tick budget 150 ticks/decision tick, 8 decision "
          "ticks/day, max 2 actions/tick, protocol version "
          f"{ev.PROTOCOL_VERSION}")
    return 0


def _print_suite_stats(entries: list[dict]) -> None:
    stats = ev.suite_stats(entries)
    print(f"runs: {stats['n']}")
    if stats["median"] is not None:
        print(f"median composite: {stats['median']:.1f}")
        print(f"IQR: {stats['q1']:.1f}-{stats['q3']:.1f}")
        print(f"min/max: {stats['min']:.1f} / {stats['max']:.1f}")
    if stats["survival_rate"] is not None:
        print(f"survival rate: {stats['survival_rate']:.0%}")
    if stats["both_repeats_survived_rate"] is not None:
        print("both repeats survived: "
              f"{stats['both_repeats_survived_rate']:.0%}")
    for sid, s in stats["per_scenario"].items():
        med = (f"{s['median']:.1f}" if s["median"] is not None
               else "n/a")
        print(f"  {sid}: n={s['n']} median={med} "
              f"survival={s['survival_rate']:.0%}")


def cmd_replay(args) -> int:
    """Score recorded logs and compute suite stats (offline).
    Verifies the stats + leaderboard path without the live game.
    Logs are assigned scenario/repeat in the order given."""
    if not args.logs:
        print("replay needs --logs (recorded run logs)", file=sys.stderr)
        return 2
    # GLM P4: replay scores with the Store and events journal,
    # like a live run — a replay without them reproduces the old
    # structural lives=100/needs=100. A replay of an old log
    # against the LIVE store is only valid while that store still
    # holds the run's timeline (the daemon wipes it on reload);
    # the manifest evidence records the basis either way.
    store = _resolve_store(args.store)
    events_path = _resolve_events(args.events)
    entries = []
    manifests = []
    try:
        for i, log in enumerate(args.logs):
            repeat = i + 1
            try:
                manifest = _build_manifest(
                    log, args.scenario, args.tier, repeat,
                    _harness_commit(), store=store,
                    events_path=events_path)
            except ValueError as e:
                # A year replay of a non-year log (or vice versa):
                # the manifest builder refuses rather than scoring
                # a log as the wrong tier.
                print(f"{log}: not a {args.tier} run ({e})",
                      file=sys.stderr)
                return 2
            manifest["manifest_path"] = str(
                Path(str(log) + (".year-manifest.json"
                                 if args.tier == "year"
                                 else ".manifest.json")))
            manifest["harness_version"] = _harness_commit()
            manifests.append(manifest)
            v2 = manifest["score_v2"]
            entries.append({
                "composite": v2["composite_v1"],
                "survived": manifest["validity"] == "valid",
                "scenario_id": args.scenario,
                "run_log": log,
            })
            print(f"{log}: v1 {v2['composite_v1']:.1f} "
                  f"v2 {v2['composite_v2']} "
                  f"({v2['v2_status']}) validity={manifest['validity']}"
                  + (f" cost=${manifest['efficiency']['cost_usd']:.4f}"
                     if manifest['efficiency']['cost_usd'] is not None
                     else ""))
            if args.write_manifests:
                _write_manifest(log, args.scenario, args.tier, repeat,
                                _harness_commit(), store=store,
                                events_path=events_path)
    finally:
        if store is not None:
            store.close()
    _print_suite_stats(entries)
    if args.record:
        lb = Leaderboard(args.db or default_scores_db_path())
        for m in manifests:
            lb.record_eval(m)
        lb.close()
        print(f"recorded {len(manifests)} eval row(s)")
    return 0


def _restore_anchor() -> bool:
    """Restore the S0 clean base into the working save dir.

    reload_fort.py loads the named folder as-is; it never restores
    the pristine base, so without this step repeats would start
    from wherever the previous repeat left the save instead of
    from identical conditions. The running game plays the pinned
    04-12 save, never this dir, so the copy is safe mid-run; and
    between repeats the game is paused (the driver leaves it so),
    so nothing writes to this dir during the copy.
    """
    try:
        if ANCHOR_DIR.exists():
            shutil.rmtree(ANCHOR_DIR)
        shutil.copytree(CLEAN_BASE, ANCHOR_DIR)
    except OSError as exc:
        print(f"reload: cannot restore the clean base: {exc}",
              file=sys.stderr)
        return False
    print("reload: S0 clean base restored from saves-clean",
          flush=True)
    return True


def _write_reload_request() -> bool:
    """Atomically write the supervisor reload request (temp + rename)."""
    cmd = (f"{VENV_PYTHON} {HARNESS / 'scripts' / 'reload_fort.py'} "
           f"{ANCHOR_SAVE} --exact")
    try:
        REQUEST_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = REQUEST_FILE.with_name(REQUEST_FILE.name + ".tmp")
        tmp.write_text(cmd + "\n", encoding="utf-8")
        os.replace(tmp, REQUEST_FILE)
    except OSError as exc:
        print(f"reload: cannot write request file: {exc}",
              file=sys.stderr)
        return False
    return True


def _wait_daemon_healthy(url: str | None = None,
                        timeout: float = 600.0) -> bool:
    """Poll /v1/health until the fresh daemon answers (no auth).

    ``url`` defaults to the live daemon; the ``run`` /
    ``baselines`` subcommands pass the resolved target so a
    scratch run polls the scratch daemon instead.
    """
    url = url or DAEMON_URL
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(
                    url + "/v1/health", timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok") and data.get("df_reachable"):
                return True
        except Exception:  # noqa: BLE001 - daemon still down
            pass
        time.sleep(5.0)
    return False


def _retryable_snapshot_503(exc: object) -> bool:
    """True when ``exc`` is the daemon's retryable snapshot 503.

    The snapshot route 503s COLLECT_IN_PROGRESS while its cache is
    still warming (snapshot-pre-tick-guard, 2026-12-07) or a collect
    holds rpc_lock — both transient, both gone once the first tick
    lands. The code comes from the daemon's ``{"error": {"code":
    ...}}`` body (same shape hal_decider's _error_code reads); a
    body that does not parse, or a code that is not the retryable
    one, is not retryable. Malformed input degrades to "not
    retryable", never a raise — the caller's except path is the
    fail-fast one.
    """
    if not isinstance(exc, urllib.error.HTTPError):
        return False
    if exc.code != 503:
        return False
    try:
        detail = json.loads(exc.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - unparseable is not retryable
        return False
    if not isinstance(detail, dict):
        return False
    error = detail.get("error")
    if not isinstance(error, dict):
        return False
    return error.get("code") == "COLLECT_IN_PROGRESS"


def _anchor_loaded(url: str | None = None,
                   token_path: Path | None = None) -> bool:
    """Verify the reloaded fort IS the S0 anchor: paused, 7
    citizens, in-game April year 125. The live fort has 9 citizens
    at 125-07-10, so this distinguishes the two. Uses the live
    snapshot, not /v1/status (stale after a restart). One retry:
    the first snapshot after a daemon restart was observed empty.
    A retryable snapshot 503 (COLLECT_IN_PROGRESS, cache still
    warming — this check runs right after _wait_daemon_healthy,
    i.e. inside the ~80 s warming window) waits instead of
    failing: it retries every 10 s until the cache warms, bounded
    by 150 s. ``url`` / ``token_path`` default to the live target;
    the ``run`` / ``baselines`` subcommands pass the resolved
    target.
    """
    url = url or DAEMON_URL
    token_path = token_path or TOKEN_FILE
    warm_deadline = time.monotonic() + 150.0
    attempts = 0
    while True:
        try:
            token = token_path.read_text(encoding="utf-8").strip()
            req = urllib.request.Request(
                url + "/v1/snapshot",
                headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = data.get("text", "")
        except urllib.error.HTTPError as exc:
            if (_retryable_snapshot_503(exc)
                    and time.monotonic() < warm_deadline):
                print("reload: snapshot cache still warming; "
                      "retrying shortly", file=sys.stderr)
                time.sleep(10.0)
                continue
            print(f"reload: snapshot check failed: {exc}",
                  file=sys.stderr)
            return False
        except Exception as exc:  # noqa: BLE001
            print(f"reload: snapshot check failed: {exc}",
                  file=sys.stderr)
            return False
        if not text:
            attempts += 1
            if attempts == 1:
                time.sleep(30.0)
                continue
            print("reload: snapshot came back empty", file=sys.stderr)
            return False
        break
    header = text[:400]
    if "paused: True" not in header:
        print(f"reload: anchor not paused: {header[:200]!r}",
              file=sys.stderr)
        return False
    if "125-04-01" not in header:
        print(f"reload: anchor date wrong: {header[:200]!r}",
              file=sys.stderr)
        return False
    m = (re.search(r"Population: (\d+) citizens", text)
         or re.search(r"status: .*?\((\d+) citizens", text))
    if m is None or int(m.group(1)) != 7:
        print(f"reload: anchor citizens wrong: {header[:200]!r}",
              file=sys.stderr)
        return False
    print("reload: anchor verified live (125-04, 7 citizens, "
          "paused)", flush=True)
    return True


def _reload_anchor(url: str | None = None,
                   token_path: Path | None = None) -> bool:
    """Reload the S0 clean base via the supervisor.

    ``url`` / ``token_path`` default to the live target; the
    ``run`` / ``baselines`` subcommands pass the resolved target.

    The supervisor owns the main DF, so the anchor reload is a
    request, not a kill: restore the clean base, write the reload
    request, restart the DF unit, and wait for the fresh daemon
    to report the anchor loaded and paused. Returns False when
    any step fails; the caller aborts the suite (a run on the
    wrong fort would poison the benchmark).
    """
    if not _restore_anchor():
        return False
    if not _write_reload_request():
        return False
    print("reload: requested S0 anchor via supervisor; restarting "
          "urist-df-main.service ...", flush=True)
    proc = subprocess.run(
        ["systemctl", "restart", "urist-df-main.service"],
        capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        print(f"reload: systemctl restart failed: "
              f"{proc.stderr[-1000:]}", file=sys.stderr)
        return False
    if not _wait_daemon_healthy(url):
        print("reload: daemon did not come back healthy after "
              "the supervisor reload", file=sys.stderr)
        return False
    if not _anchor_loaded(url, token_path):
        print("reload: anchor check FAILED — the reloaded fort "
              "is not the S0 anchor", file=sys.stderr)
        return False
    print("reload: GUARD 1 OK — S0 anchor loaded via supervisor, "
          "game paused, daemon healthy", flush=True)
    return True


def _prepare_anchor(url: str, token_path: Path) -> bool:
    """Get the S0 anchor loaded on the TARGET, safely.

    Live target: the supervisor reload protocol (_reload_anchor).
    Scratch target: NEVER the supervisor — _reload_anchor restores
    into the main DF tree, writes the live reload-request and
    restarts urist-df-main.service, so a scratch-targeted run
    would hijack the live fort. The operator's bringup loads the
    pristine anchor on the scratch stack; here we only verify it
    is loaded and paused, and refuse otherwise (a benchmark on
    the wrong fort poisons the record)."""
    if is_live_target(url, token_path):
        return _reload_anchor(url, token_path)
    if not _wait_daemon_healthy(url):
        print("scratch daemon not healthy; aborting", file=sys.stderr)
        return False
    if not _anchor_loaded(url, token_path):
        print("scratch target does not hold the pristine S0 anchor "
              "(125-04-01, 7 citizens, paused); load it via the "
              "scratch bringup first — refusing to run",
              file=sys.stderr)
        return False
    print("reload: scratch anchor verified in place (no supervisor "
          "reload; live fort untouched)", flush=True)
    return True


def cmd_run(args) -> int:
    """Execute a tier live. Gated: refuses without --allow-live
    (live runs are scheduled by the main chat)."""
    if not args.allow_live:
        print("live runs are scheduled by the main chat: the live "
              "fort is serialized and only one track drives it at a "
              "time, only after the diary commit lands. Re-run with "
              "--allow-live once your turn is scheduled.",
              file=sys.stderr)
        return 2
    registry = ev.load_scenarios()
    by_id = {s["id"]: s for s in registry["scenarios"]}
    days = TIERS[args.tier]["days"]
    commit = _harness_commit()
    # The driver resolves a bare Free Pi default to the
    # FreeInference default (m1_driver.M1Driver); mirror it here
    # so the suite log records the model that actually ran.
    model = args.model
    if args.provider == "freeinference" and model == FREEPI_MODEL:
        model = FREEINFERENCE_MODEL
    suite_ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    suite_log: dict[str, object] = {
        "tier": args.tier, "model": model,
        "provider": args.provider,
        "harness_commit": commit, "runs": [],
        "discarded_reruns": [],
    }
    url, token_path = resolve_target(args)
    lb = Leaderboard(args.db or default_scores_db_path())
    # GLM P4: the live run's manifest is scored with the Store
    # and events journal it just produced.
    store = _resolve_store(args.store,
                           getattr(args, "state_dir", None))
    events_path = _resolve_events(args.events,
                                  getattr(args, "state_dir", None))
    try:
        for scenario_id, repeat in _matrix(args.tier):
            scenario = by_id[scenario_id]
            if not scenario.get("verified"):
                print(f"{scenario_id}: UNVERIFIED scenario — "
                      "generate it live twice from its registry "
                      "entry first; skipping", file=sys.stderr)
                suite_log["runs"].append({
                    "scenario": scenario_id, "repeat": repeat,
                    "status": "skipped-unverified-scenario"})
                continue
            if scenario_id != "S0":
                print(f"{scenario_id}: live generation not wired "
                      "into the runner yet; skipping", file=sys.stderr)
                suite_log["runs"].append({
                    "scenario": scenario_id, "repeat": repeat,
                    "status": "skipped-generation-not-wired"})
                continue
            attempt = 0
            while attempt < 3:
                attempt += 1
                if not _prepare_anchor(url, token_path):
                    print("reload failed; aborting suite",
                          file=sys.stderr)
                    return 1
                log_path = (HARNESS / "logs" /
                            f"eval-{args.tier}-{scenario_id}-"
                            f"r{repeat}-{suite_ts}.jsonl")
                driver_cmd = [str(VENV_PYTHON),
                              str(HARNESS / "scripts" / "m1_driver.py"),
                              "--days", str(days), "--model", model,
                              "--provider", args.provider,
                              "--out", str(log_path)]
                if (getattr(args, "daemon_url", None)
                        or getattr(args, "token_path", None)
                        or getattr(args, "state_dir", None)):
                    # The reload just targeted the flagged daemon;
                    # the driver must follow it, not fall back to
                    # live. A bare run passes no flags (unchanged).
                    driver_cmd += ["--daemon-url", url,
                                   "--token-path", str(token_path)]
                    if getattr(args, "state_dir", None):
                        # Without --state-dir the driver's periodic
                        # quicksave is never attempted (unverified,
                        # no backup — live 2026-12-14: VM restart
                        # at day 13 lost the whole run).
                        driver_cmd += ["--state-dir",
                                       str(args.state_dir)]
                rc = subprocess.run(driver_cmd).returncode
                if rc != 0:
                    print(f"driver exited {rc}; treating as "
                          "infrastructure failure", file=sys.stderr)
                    suite_log["discarded_reruns"].append({
                        "scenario": scenario_id, "repeat": repeat,
                        "attempt": attempt, "reason": "driver exit "
                        f"{rc}"})
                    continue
                try:
                    manifest = _build_manifest(
                        log_path, scenario_id, args.tier, repeat,
                        commit, store=store,
                        events_path=events_path, model=model)
                except ValueError as e:
                    # The driver ran the wrong length for the tier
                    # (days_planned != tier days): discard like any
                    # other invalid run and rerun, up to 3 attempts.
                    print(f"{scenario_id} r{repeat}: discarded "
                          f"(not a {args.tier} run: {e})",
                          file=sys.stderr)
                    suite_log["discarded_reruns"].append({
                        "scenario": scenario_id, "repeat": repeat,
                        "attempt": attempt, "reason": str(e)})
                    continue
                manifest_path = _write_manifest(
                    log_path, scenario_id, args.tier, repeat, commit,
                    store=store, events_path=events_path, model=model)
                manifest["manifest_path"] = str(manifest_path)
                if manifest["validity"] == "discarded":
                    print(f"{scenario_id} r{repeat}: discarded "
                          f"({manifest['validity_reason']}); "
                          "rerunning", file=sys.stderr)
                    suite_log["discarded_reruns"].append({
                        "scenario": scenario_id, "repeat": repeat,
                        "attempt": attempt,
                        "reason": manifest["validity_reason"]})
                    continue
                lb.record_eval(manifest)
                run_entry = {
                    "scenario": scenario_id, "repeat": repeat,
                    "attempt": attempt, "run_log": str(log_path),
                    "manifest": str(manifest_path),
                    "validity": manifest["validity"],
                    "composite_v1": manifest["score_v1"]["composite"],
                    "composite_v2": manifest["score_v2"]
                    ["composite_v2"]}
                if "year" in manifest:
                    # The year block rides into the suite log so a
                    # year suite is auditable without re-reading
                    # each manifest.
                    run_entry["year"] = manifest["year"]
                suite_log["runs"].append(run_entry)
                print(f"{scenario_id} r{repeat}: v1 "
                      f"{manifest['score_v1']['composite']:.1f} "
                      f"validity={manifest['validity']}")
                break
            else:
                print(f"{scenario_id} r{repeat}: discarded 3 times; "
                      "giving up on this run", file=sys.stderr)
                suite_log["runs"].append({
                    "scenario": scenario_id, "repeat": repeat,
                    "status": "abandoned-after-3-discards"})
    finally:
        if store is not None:
            store.close()
        lb.close()
        suite_path = (HARNESS / "logs" /
                      f"eval-suite-{suite_ts}.json")
        suite_path.write_text(json.dumps(suite_log, indent=2),
                              encoding="utf-8")
        print(f"suite manifest: {suite_path}")
    return 0


def cmd_leaderboard(args) -> int:
    lb = Leaderboard(args.db or default_scores_db_path())
    eval_rows = lb.list_eval()
    v1_rows = lb.list_scores()
    lb.close()
    out = Path(args.out) if args.out else HARNESS / "docs" / "LEADERBOARD.md"
    out.write_text(ev.render_leaderboard_md(eval_rows, v1_rows),
                   encoding="utf-8")
    print(f"wrote {out} ({len(eval_rows)} eval row(s), "
          f"{len(v1_rows)} v1 row(s))")
    return 0


def cmd_baselines(args) -> int:
    """Run one baseline live (S0 anchor, --tier, 1 repeat).
    Gated: refuses without --allow-live (live runs are scheduled
    by the main chat; the live fort is serialized). The no-op
    baseline uses the driver's --noop (never acts); the scripted
    baseline uses --scripted (the harness's checklist applied in
    order, no model). Both driver routes exist (track 4); the
    full multi-repeat, multi-scenario baseline suite is R2-6
    work, not this command."""
    if not args.allow_live:
        print("live runs are scheduled by the main chat: the live "
              "fort is serialized and only one track drives it at a "
              "time. Re-run with --allow-live once your turn is "
              "scheduled.", file=sys.stderr)
        return 2
    model = "noop" if args.kind == "noop" else "scripted"
    flag = "--noop" if args.kind == "noop" else "--scripted"
    tier = getattr(args, "tier", None) or "day"
    days = TIERS[tier]["days"]
    url, token_path = resolve_target(args)
    if not _prepare_anchor(url, token_path):
        print("reload failed; aborting baseline", file=sys.stderr)
        return 1
    suite_ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    log_path = (HARNESS / "logs" /
                f"eval-baseline-{args.kind}-{tier}-S0-"
                f"{suite_ts}.jsonl")
    window = getattr(args, "window", None) or 150
    driver_cmd = [str(VENV_PYTHON),
                  str(HARNESS / "scripts" / "m1_driver.py"),
                  "--days", str(days), "--window", str(window),
                  flag, "--out", str(log_path)]
    if (getattr(args, "daemon_url", None)
            or getattr(args, "token_path", None)
            or getattr(args, "state_dir", None)):
        # As in cmd_run: the driver must follow the flagged
        # daemon, not fall back to live.
        driver_cmd += ["--daemon-url", url,
                       "--token-path", str(token_path)]
        if getattr(args, "state_dir", None):
            driver_cmd += ["--state-dir", str(args.state_dir)]
    rc = subprocess.run(driver_cmd).returncode
    if rc != 0:
        print(f"driver exited {rc}; baseline failed",
              file=sys.stderr)
        return 1
    commit = _harness_commit()
    store = _resolve_store(args.store,
                           getattr(args, "state_dir", None))
    events_path = _resolve_events(args.events,
                                  getattr(args, "state_dir", None))
    manifest = _build_manifest(
        log_path, "S0", tier, 1, commit, store=store,
        events_path=events_path, model=model)
    manifest_path = _write_manifest(
        log_path, "S0", tier, 1, commit, store=store,
        events_path=events_path, model=model)
    manifest["manifest_path"] = str(manifest_path)
    if manifest["validity"] == "discarded":
        print(f"baseline discarded ({manifest['validity_reason']})",
              file=sys.stderr)
        if store is not None:
            store.close()
        return 1
    lb = Leaderboard(args.db or default_scores_db_path())
    try:
        lb.record_eval(manifest)
    finally:
        lb.close()
        if store is not None:
            store.close()
    print(f"{args.kind} baseline: v1 "
          f"{manifest['score_v1']['composite']:.1f} "
          f"validity={manifest['validity']} "
          f"manifest={manifest_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    p_plan = sub.add_parser("plan", help="print a tier's run matrix")
    p_plan.add_argument("--tier", required=True, choices=TIERS)
    p_plan.set_defaults(fn=cmd_plan)
    p_replay = sub.add_parser("replay",
                              help="score recorded logs offline")
    p_replay.add_argument("--tier", required=True, choices=TIERS)
    p_replay.add_argument("--model", default=None)
    p_replay.add_argument("--scenario", default="S0")
    p_replay.add_argument("--logs", nargs="+", default=[])
    p_replay.add_argument("--record", action="store_true")
    p_replay.add_argument("--write-manifests", action="store_true")
    p_replay.add_argument("--store", default=None,
                          help="world.db path (default: daemon "
                          "state dir)")
    p_replay.add_argument("--events", default=None,
                          help="events.jsonl path (default: daemon "
                          "state dir)")
    p_replay.add_argument("--db", default=None)
    p_replay.set_defaults(fn=cmd_replay)
    p_run = sub.add_parser("run", help="execute a tier live")
    p_run.add_argument("--tier", required=True, choices=TIERS)
    p_run.add_argument("--model", required=True)
    p_run.add_argument("--provider", default="freepi",
                       choices=["freepi", "freeinference"])
    p_run.add_argument("--allow-live", action="store_true")
    p_run.add_argument("--daemon-url", default=None,
                       help="daemon URL (default: live S2 daemon)")
    p_run.add_argument("--token-path", default=None,
                       help="daemon token file (default: S2 "
                       "state-dir token)")
    p_run.add_argument("--state-dir", default=None,
                       help="daemon state dir: derives the token "
                       "(DIR/token)")
    p_run.add_argument("--store", default=None,
                       help="world.db path (default: daemon state "
                       "dir)")
    p_run.add_argument("--events", default=None,
                       help="events.jsonl path (default: daemon "
                       "state dir)")
    p_run.add_argument("--db", default=None)
    p_run.set_defaults(fn=cmd_run)
    p_lb = sub.add_parser("leaderboard",
                          help="regenerate docs/LEADERBOARD.md")
    p_lb.add_argument("--db", default=None)
    p_lb.add_argument("--out", default=None)
    p_lb.set_defaults(fn=cmd_leaderboard)
    p_base = sub.add_parser("baselines", help="run one baseline live")
    p_base.add_argument("--kind", required=True,
                        choices=["noop", "scripted"])
    p_base.add_argument("--window", type=int, default=150,
                        help="ticks advanced per decision tick "
                             "(tier protocol 150; a scripted "
                             "baseline may widen it — the value "
                             "is recorded in the run log)")
    p_base.add_argument("--tier", default="day", choices=TIERS,
                        help="baseline length (default day; season "
                             "= 84d anchor baseline)")
    p_base.add_argument("--allow-live", action="store_true")
    p_base.add_argument("--daemon-url", default=None,
                        help="daemon URL (default: live S2 daemon)")
    p_base.add_argument("--token-path", default=None,
                        help="daemon token file (default: S2 "
                        "state-dir token)")
    p_base.add_argument("--state-dir", default=None,
                        help="daemon state dir: derives the token "
                        "(DIR/token)")
    p_base.add_argument("--store", default=None,
                        help="world.db path (default: daemon state "
                        "dir)")
    p_base.add_argument("--events", default=None,
                        help="events.jsonl path (default: daemon "
                        "state dir)")
    p_base.add_argument("--db", default=None)
    p_base.set_defaults(fn=cmd_baselines)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())

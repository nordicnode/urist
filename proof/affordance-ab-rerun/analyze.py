"""Futile-proposal rate per covered family, from a driver run log (JSONL).

Usage: python3 analyze.py <run.jsonl> [label]
Reads kind=action records: name, ok, reason, model_reason, params.
queue_job maps by params.job; other actions map by name.
Also reports decision ticks (distinct tick_no values with a
model_call) and the run_end reason, so an arm that ended on the
day cap instead of --max-ticks is visible in the output.

Same family mapping as the fixed-baseline A/B's /tmp/sa_analyze.py
(2026-12-05), so the re-run rates are directly comparable.
"""
import json, sys
from collections import Counter, defaultdict

JOB_TO_FAMILY = {
    "brew": "brew", "cook": "cook", "make_craft": "craft",
    "make_barrel": "carpenter", "make_bed": "carpenter",
    "make_chair": "carpenter", "weave_cloth": "weave",
    "make_garment": "garments", "make_slab": "slab",
    "smelt_ore": "smelt", "forge_weapon": "forge",
    "forge_armor": "forge", "forge_item": "forge",
    "make_charcoal": "charcoal",
}
ACTION_TO_FAMILY = {
    "build_workshop": "build", "dig_to_completion": "dig",
    "designate_dig": "dig", "designate_gather": "gather",
    "set_farm_crop": "farm", "build_farm_plot": "farm",
    "manager_order_create": "manager-order", "build_depot": "depot",
}
COVERED = set(JOB_TO_FAMILY.values()) | set(ACTION_TO_FAMILY.values())

path, label = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else sys.argv[1])
actions = []
decision_ticks = set()
run_end = None
prompt_tokens = []
for line in open(path):
    try:
        d = json.loads(line)
    except Exception:
        continue
    kind = d.get("kind")
    if kind == "action":
        actions.append(d)
    elif kind == "model_call":
        decision_ticks.add(d.get("tick_no"))
        if isinstance(d.get("prompt_tokens"), int):
            prompt_tokens.append(d["prompt_tokens"])
    elif kind == "run_end":
        run_end = d.get("reason")
print(f"=== {label}: {len(actions)} executed proposals, "
      f"{len(decision_ticks)} decision ticks {sorted(decision_ticks)}, "
      f"run_end={run_end!r} ===")
if prompt_tokens:
    print(f"first-call prompt tokens: {prompt_tokens[0]} "
          f"(all: {prompt_tokens})")
fam = defaultdict(lambda: [0, 0])
fail_texts = Counter()
uncovered_ok0 = Counter()
for d in actions:
    name = d.get("name")
    ok = d.get("ok") is True
    if name == "queue_job":
        job = (d.get("params") or {}).get("job")
        fam_name = JOB_TO_FAMILY.get(job, f"queue_job:{job}")
    else:
        fam_name = ACTION_TO_FAMILY.get(name, f"other:{name}")
    fam[fam_name][0] += 1
    if not ok:
        fam[fam_name][1] += 1
        if fam_name in COVERED:
            fail_texts[(fam_name, (d.get("reason") or "")[:120])] += 1
        else:
            uncovered_ok0[fam_name] += 1
cov_tot = sum(v[0] for k, v in fam.items() if k in COVERED)
cov_ok0 = sum(v[1] for k, v in fam.items() if k in COVERED)
if cov_tot:
    print(f"covered families: {cov_tot} proposals, {cov_ok0} ok=0 "
          f"-> futile rate {100.0 * cov_ok0 / cov_tot:.1f}%")
else:
    print("covered families: 0 proposals")
print(f"overall: {len(actions)} proposals, "
      f"{sum(1 for d in actions if d.get('ok') is not True)} ok=0")
print("--- per covered family (proposals / ok=0 / rate) ---")
for k in sorted(COVERED):
    t, z = fam.get(k, [0, 0])
    print(f"  {k:14s} {t:3d} / {z:3d} / "
          f"{(100.0 * z / t if t else 0):5.1f}%")
print("--- other actions with ok=0 ---")
for k, z in sorted(uncovered_ok0.items()):
    print(f"  {k}: {z} ok=0 of {fam[k][0]}")
print("--- covered ok=0 reasons ---")
for (k, txt), n in fail_texts.most_common(15):
    print(f"  [{k}] x{n}: {txt}")
print("--- all proposals (tick, family, ok, model_reason) ---")
for d in actions:
    name = d.get("name")
    if name == "queue_job":
        fn = JOB_TO_FAMILY.get((d.get("params") or {}).get("job"), "?")
    else:
        fn = ACTION_TO_FAMILY.get(name, name)
    print(f"  t{d.get('tick_no')} {fn:14s} ok={str(d.get('ok')):5s} "
          f"{(d.get('model_reason') or '')[:100]}")

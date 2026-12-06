"""Per-tick snapshot check: does each tick snapshot text carry Affordances
section and a gather line? Also print harness_commit + first/last ts."""
import json
import re

for arm in ("A", "B"):
    with open(f"/home/mikey/urist/proof/affordance-ab-rerun/arm{arm}.jsonl") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    print(f"===== arm {arm} =====")
    print("harness_commit row0:", rows[0].get("harness_commit"))
    print("model:", rows[0].get("model"), "mock:", rows[0].get("mock"),
          "scripted:", rows[0].get("scripted"), "guidance_off:", rows[0].get("guidance_off"))
    print("first ts:", rows[0].get("ts"), "last ts:", rows[-1].get("ts"))
    for r in rows:
        if r.get("kind") == "snapshot":
            text = r.get("text", "")
            aff = "Affordances" in text
            glines = [ln for ln in text.splitlines()
                      if re.match(r"\s*gather\s*:", ln, re.I)
                      or re.search(r"(?i)^\s*gather\b", ln)]
            print(f"  tick_no={r['tick_no']} ts={r['ts']} affordances_section={aff} "
                  f"gather_lines={glines}")
            # also: any line mentioning gather box coords
            for ln in text.splitlines():
                if "gather box" in ln.lower():
                    print("    GATHER-BOX LINE:", ln)
    print()

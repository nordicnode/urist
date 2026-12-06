"""Extract gather-related rows from A/B jsonl + locate 'gather' in snap0 text."""
import json
import re

for arm in ("A", "B"):
    print(f"===== arm {arm} jsonl gather rows =====")
    with open(f"/home/mikey/urist/proof/affordance-ab-rerun/arm{arm}.jsonl") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    print("total rows:", len(rows), "keys of row0:", sorted(rows[0].keys()))
    for r in rows:
        blob = json.dumps(r)
        if "gather" in blob.lower():
            print(json.dumps(r)[:1500])
            print("---")
    print()

# where does 'gather' appear in snap0 text?
for arm in ("A", "B"):
    d = json.load(open(f"/home/mikey/urist/proof/affordance-ab-rerun/arm{arm}_snap0.json"))
    text = d.get("text", "")
    print(f"===== arm {arm} snap0 text 'gather' occurrences =====")
    for m in re.finditer(r"gather", text, re.I):
        s = max(0, m.start() - 120)
        e = min(len(text), m.end() + 120)
        print("...", text[s:e].replace("\n", " | "), "...")
        print("---")

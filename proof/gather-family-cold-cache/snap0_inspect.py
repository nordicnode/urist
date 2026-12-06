"""Inspect A/B snap0 JSONs: gather family in Affordances section? Gather line?"""
import json
import re
import sys

for arm in ("A", "B"):
    d = json.load(open(f"/home/mikey/urist/proof/affordance-ab-rerun/arm{arm}_snap0.json"))
    print(f"=== arm {arm} ===")
    print("tick:", d.get("tick"), "date:", d.get("date"), "fresh:", d.get("fresh"))
    print("top keys:", sorted(d.keys()))
    sections = d.get("sections") or {}
    print("section keys:", sorted(sections.keys()))
    aff = sections.get("affordances")
    if aff is None:
        print("NO affordances section")
    else:
        print("--- affordances section ---")
        print(aff)
        print("--- end ---")
        for line in aff.splitlines():
            if "gather" in line.lower():
                print(f"GATHER LINE: {line}")
    text = d.get("text", "")
    m = re.search(r"(?im)^.*\bgather\b.*$", text)
    print("gather word in full text:", bool(re.search(r"gather", text, re.I)))
    # find the Gather line (planner snapshot line, e.g. 'Gather: ...')
    for line in text.splitlines():
        if re.match(r"(?i)\s*gather\s*:", line):
            print("TEXT GATHER LINE:", line)
    print()

"""Fixture-grounded job_type names (2026-12-11 small-fixes).

Every df.job_type name string in production Lua/Python must exist
in the live-enumerated runtime enum
(tests/fixtures/runtime-enums-0.47.05-r8.json, enumerated live
2026-12-04). Dead names never match a real job and silently
disable the rule that lists them: jobs.lua MAKE_MATERIAL_TYPES
carried MakeShirt/MakeTrousers (live: MakeArmor/MakePants),
industries FUEL_JOB_TYPES carried MakeClay*/Glaze* (kiln jobs
are CustomReactions), survival/dwarves/perf carried Haul*/
BrewDrink/StoreItem (no such job types).

Detection, offline: a string collection (set/list/tuple/dict
keys) in src/ or scripts/ where at least two members are live
job_type names is a job-type collection, so every PascalCase
member must be live; Lua ``Name = true`` tables likewise;
``df.job_type.Name`` references must be live. A genuinely mixed
collection gets an explicit allowlist entry with a reason, not
a weaker check.
"""

import ast
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = json.loads(
    (ROOT / "tests" / "fixtures"
     / "runtime-enums-0.47.05-r8.json").read_text())
LIVE = {name for name in FIXTURE["job_types"] if name}
LIVE_INDEX = {name: i for i, name in enumerate(FIXTURE["job_types"])
              if name}
ITEM_TYPES = {name for name in FIXTURE["item_types"] if name}
PASCAL = re.compile(r"^[A-Z][a-z]+(?:[A-Z][a-z0-9]*)*$")

# (path, name) -> reason, for a PascalCase member of a job-type
# collection that is deliberately not a job_type name.
ALLOWLIST: dict[tuple[str, str], str] = {}


def _check_collection(path, names, problems):
    live = [n for n in names if n in LIVE]
    if len(live) < 2:
        return
    for name in names:
        if name not in LIVE and PASCAL.match(name) \
                and (path, name) not in ALLOWLIST:
            problems.append(f"{path}: {name!r} is not a live "
                            f"df.job_type name")


class TestJobTypeNamesLive(unittest.TestCase):
    def test_python_collections(self):
        problems = []
        for base in ("src", "scripts"):
            for path in sorted((ROOT / base).rglob("*.py")):
                rel = str(path.relative_to(ROOT))
                tree = ast.parse(path.read_text())
                for node in ast.walk(tree):
                    if isinstance(node, (ast.Set, ast.List,
                                         ast.Tuple)):
                        names = [e.value for e in node.elts
                                 if isinstance(e, ast.Constant)
                                 and isinstance(e.value, str)]
                        _check_collection(rel, names, problems)
                    elif isinstance(node, ast.Dict):
                        names = [k.value for k in node.keys
                                 if isinstance(k, ast.Constant)
                                 and isinstance(k.value, str)]
                        _check_collection(rel, names, problems)
        self.assertEqual(problems, [])

    def test_lua_tables_and_enum_refs(self):
        problems = []
        for base in ("src", "scripts"):
            for path in sorted((ROOT / base).rglob("*.lua")):
                rel = str(path.relative_to(ROOT))
                text = path.read_text()
                for match in re.finditer(r"\{([^{}]*)\}", text,
                                         re.S):
                    keys = re.findall(
                        r"\b([A-Z]\w*)\s*=\s*true", match.group(1))
                    _check_collection(rel, keys, problems)
                for match in re.finditer(
                        r"df\.job_type\.(\w+)", text):
                    if match.group(1) not in LIVE:
                        problems.append(
                            f"{rel}: df.job_type.{match.group(1)} "
                            f"is not a live df.job_type name")
        self.assertEqual(problems, [])

    def test_make_material_types_garment_names(self):
        text = (ROOT / "src" / "dfagent_harness" / "lua"
                / "jobs.lua").read_text()
        block = re.search(
            r"MAKE_MATERIAL_TYPES = \{([^}]*)\}", text).group(1)
        # Keys are job types; garment values are the product
        # item_type name (the cancel noun is the subtype def
        # name — shirt/trousers, live 2026-12-12), MakeCrafts
        # stays `true` (type noun, verified).
        pairs = {m.group(1): m.group(2) for m in re.finditer(
            r"\b(\w+) = (?:true|'([A-Z]+)')", block)}
        self.assertEqual(pairs, {
            "MakeCrafts": None, "MakeShoes": "SHOES",
            "MakeArmor": "ARMOR", "MakePants": "PANTS",
            "MakeGloves": "GLOVES", "MakeHelm": "HELM"})
        self.assertTrue(set(pairs) <= LIVE)
        for item_type in pairs.values():
            if item_type is not None:
                self.assertIn(item_type, ITEM_TYPES)

    def test_job_specs_names_match_live_index(self):
        from dfagent_harness import actions
        for key, spec in actions.JOB_SPECS.items():
            name = spec.get("job_type_name")
            if name is not None:
                self.assertIn(name, LIVE, key)
                self.assertEqual(LIVE_INDEX[name],
                                 spec["job_type"], key)

    def test_itemdef_order_types_live(self):
        from dfagent_harness import actions
        for job_type, item_type in \
                actions._itemdef_order_types().items():
            self.assertIn(job_type, LIVE)
            self.assertIn(item_type, ITEM_TYPES)


if __name__ == "__main__":
    unittest.main()

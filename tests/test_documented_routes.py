"""The design docs make claims about which HTTP routes exist.

A doc that says "GET /v1/x (UNVERIFIED: does not exist yet)" is honest
only while the route really is absent, and a doc that says a route is
wired is honest only while it stays in the table. Both directions are
pinned here, so the 2026-12-09 UNVERIFIED audit cannot drift:
`proof/unverified-audit/PROOF.md` records which marks were settled
and which stay open.

Offline only: this reads the route table, it never starts a server.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.server.handler import ROUTES  # noqa: E402


def _has(method: str, path: str) -> bool:
    return any(m == method and match(path) for m, match, _fn in ROUTES)


#: Routes the docs now claim are wired (settled 2026-12-09).
WIRED = [
    ("GET", "/v1/trading"),      # docs/TRADING.md §13.2
    ("GET", "/v1/history"),      # docs/HISTORY.md, endpoint + wiring
    ("GET", "/v1/wealth"),       # docs/EVALUATION.md wealth dimension
    ("GET", "/v1/skills"),       # docs/SKILLS.md, offering
    ("POST", "/v1/skills"),      # docs/SKILLS.md, capture
    ("GET", "/v1/reflection"),   # docs/SKILLS.md, reflection
    ("GET", "/v1/animals"),      # docs/ANIMAL_HUSBANDRY.md §17.2
    ("GET", "/v1/fishing"),      # docs/FISHING.md §13.2
    ("POST", "/v1/reflection/run"),  # docs/SKILLS.md, reflection
]

#: Routes the docs still describe as not built. If one lands, the doc
#: must change in the same commit — this list is what fails first.
NOT_BUILT = [
    ("GET", "/v1/scores"),       # docs/EVALUATION.md
    ("GET", "/v1/labor"),        # docs/LABOR.md §14.2
    ("GET", "/v1/farm"),         # docs/FARMING_PLAN.md §19.2
    ("GET", "/v1/hunting"),      # docs/HUNTING.md §16.2
    ("GET", "/v1/stockpiles"),   # docs/STOCKPILES.md §17.2
    ("GET", "/v1/waves"),        # docs/MIGRANTS.md §13.2
    ("GET", "/v1/military"),     # docs/MILITARY.md §15.2
]


def test_documented_routes_are_wired():
    for method, path in WIRED:
        assert _has(method, path), (
            f"{method} {path} is missing from ROUTES but a doc claims "
            "it is wired")


def test_documented_not_built_routes_stay_absent():
    for method, path in NOT_BUILT:
        assert not _has(method, path), (
            f"{method} {path} now exists in ROUTES: update the doc that "
            "says it does not, and this list, in the same change")


def test_trading_route_is_get_only():
    # A POST to the read route must not reach a handler: the table
    # has no POST entry for it.
    assert _has("GET", "/v1/trading")
    assert not _has("POST", "/v1/trading")

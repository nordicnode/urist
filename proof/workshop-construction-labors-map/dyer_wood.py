"""dyer_wood.py - test whether a dyer builds with WOOD material.

The stone-placed dyer #55 read mat NONE (pre-existing Dec-04 issue).
Steps: deconstruct #55, wait for it to vanish, place a fresh dyer
at (96,68,65) with WOOD (probe_material WOOD), read probe_bldg_mat.
Prints the mat read-back; does NOT run the kind (verify.py does
that if the mat is valid).
"""
import sys
import time
import json

sys.path.insert(0, '/home/mikey/urist-worktrees/workshop-construction-labors-map/src')
from dfagent_harness import actions
from dfagent_harness.observe import DFHackClient

SITE = (96, 68, 65)


def connect():
    client = DFHackClient(port=5002, timeout=60.0)
    for attempt in range(6):
        try:
            client.run_lua("dfh_print('hi')")
            return client
        except Exception as exc:
            print('retry', attempt, exc, flush=True)
            try:
                client.close()
            except Exception:
                pass
            client = DFHackClient(port=5002, timeout=60.0)
            time.sleep(10)
    raise RuntimeError('RPC connect failed')


def main():
    client = connect()
    print('deconstructing #55...', flush=True)
    res = actions.deconstruct_building(client, 55)
    print('deconstruct:', res.ok, res.reason, flush=True)

    def gone():
        cur = actions._read_section(client, 'buildings', timeout=60.0)
        return next((b for b in cur.get('list') or []
                     if b.get('id') == 55), None) is None
    out = actions._wait_for_paused(client, gone, 600.0, burst=2.0)
    print('building 55 gone:', out, flush=True)
    if not out:
        print('building 55 still present; aborting', flush=True)
        return
    site_r = actions._run_helper(
        client, 'probe_site.lua',
        {'x': SITE[0], 'y': SITE[1], 'z': SITE[2],
         'width': 3, 'height': 3,
         'from_x': None, 'from_y': None, 'from_z': None},
        timeout=60.0)
    print('site free:', site_r.get('free'), site_r.get('problems'), flush=True)
    if not site_r.get('free'):
        return
    mat = actions._run_helper(client, 'probe_material.lua',
                              {'item_type': 'WOOD'}, timeout=60.0)
    print('wood probe:', json.dumps(mat), flush=True)
    if mat.get('mat_type') in (None, -1):
        print('no wood material', flush=True)
        return
    placed = actions._helper_or_fail(
        client, 'act_build.lua',
        {'type': 'Workshop', 'subtype': 'Dyers',
         'x': SITE[0], 'y': SITE[1], 'z': SITE[2],
         'width': 3, 'height': 3,
         'mat_type': mat.get('mat_type'),
         'mat_index': mat.get('mat_index')},
        timeout=60.0)
    print('placed dyer id:', placed.get('id'), flush=True)
    pm = actions._run_helper(client, 'probe_bldg_mat.lua',
                             {'building_id': placed.get('id')},
                             timeout=60.0)
    print('probe_bldg_mat:', json.dumps(pm), flush=True)


if __name__ == '__main__':
    main()

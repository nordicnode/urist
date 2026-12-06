"""dig_big.py - probe the remaining kind sites, then dig a stone
block at z=63 (x=99-103, y=93-100) for ~9-10 boulders.
Stone 2 now; need 7 placements + 4 ashery blocks = 11.
"""
import sys
import time

sys.path.insert(0, '/home/mikey/urist-worktrees/workshop-construction-labors-map/src')
from dfagent_harness import actions
from dfagent_harness.observe import DFHackClient

sys.path.insert(0, '/home/mikey/urist-worktrees/workshop-construction-labors-map/proof/workshop-construction-labors-map')
import dig_more

SITES = {
    'tanner': (109, 88, 65),
    'leatherworks': (110, 82, 65),
    'jeweler': (85, 75, 65),
    'mechanic': (89, 70, 65),
    'dyer': (96, 68, 65),
    'mason': (120, 84, 65),
    'ashery': (101, 68, 65),
    'magmaforge': (116, 71, 65),
}
BOXES = [
    (99, 93, 63, 99, 96, 63),
    (100, 93, 63, 100, 96, 63),
    (101, 93, 63, 101, 96, 63),
    (102, 93, 63, 102, 96, 63),
    (103, 93, 63, 103, 96, 63),
    (99, 97, 63, 99, 100, 63),
    (100, 97, 63, 100, 100, 63),
    (101, 97, 63, 101, 100, 63),
    (102, 97, 63, 102, 100, 63),
]


def main():
    client = dig_more.connect()
    for kind, site in SITES.items():
        r = actions._run_helper(
            client, 'probe_site.lua',
            {'x': site[0], 'y': site[1], 'z': site[2],
             'width': 3, 'height': 3,
             'from_x': None, 'from_y': None, 'from_z': None},
            timeout=60.0)
        print('site', kind, site, 'free=', r.get('free'),
              'problems=', r.get('problems'), flush=True)
    print('stone before:', dig_more.stone(client), flush=True)
    for box in BOXES:
        dig_more.dig_box(client, box)
        print('stone now:', dig_more.stone(client), flush=True)
    print('stone final:', dig_more.stone(client), flush=True)


if __name__ == '__main__':
    main()

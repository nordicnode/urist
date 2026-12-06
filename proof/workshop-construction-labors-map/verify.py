"""verify.py - ground WORKSHOP_CONSTRUCTION_LABORS kinds live on scratch.

Per kind:
  Phase A - candidate labor(s) OFF on every sane holder, place the
  workshop with the same helpers as actions.build_workshop, poll the
  ConstructBuilding job claim. A claim by a dwarf holding none of the
  candidate labors is VG-55: the kind stays unmapped.
  No claim in PHASE_A_TICKS -> Phase B: enable ONE candidate on an
  idle sane citizen, observe the same pending workshop. Claim by the
  enabled citizen -> grounded to that labor. Claim by anyone else ->
  VG-55 (late). No claim in PHASE_B_TICKS -> next candidate, else
  unmapped.

Placement uses the same helpers as the build action (probe_site,
probe_material, act_build, probe_bldg_mat) and the VG-34 guard
(_pending_workshop_construction): a second build is never placed
on a kind that is already pending.

Usage:
  verify.py --kinds carpenter,still,kitchen
  verify.py --kinds all --resume
"""
import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, '/home/mikey/urist-worktrees/workshop-construction-labors-map/src')
from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

HERE = Path('/home/mikey/urist-worktrees/workshop-construction-labors-map/proof/workshop-construction-labors-map')
STATE_DIR = Path('/home/mikey/urist/scratch/workshop-construction-labors-map/state')
BASE = 'http://127.0.0.1:8787'
RPC_PORT = 5002
TOKEN = (STATE_DIR / 'token').read_text().strip()
OUT = HERE / 'verify.jsonl'
SUMMARY = HERE / 'verify-summary.json'

PHASE_A_TICKS = 3000
PHASE_B_TICKS = 6000
BUILD_TICKS = 6000
BLOCKS_TICKS = 12000
POLL_S = 4.0

INSANE_MOODS = (5, 6, 7)
BABY_MOOD = 8


class PlacementFailed(Exception):
    pass


def log(obj):
    obj['t_wall'] = time.time()
    with OUT.open('a') as f:
        f.write(json.dumps(obj, default=str) + chr(10))
    print(json.dumps(obj, default=str)[:500], flush=True)


def req(method, path, body=None, timeout=120.0):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={'Authorization': 'Bearer ' + TOKEN,
                 'Content-Type': 'application/json'})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read())


def connect():
    client = DFHackClient(port=RPC_PORT, timeout=60.0)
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
            client = DFHackClient(port=RPC_PORT, timeout=60.0)
            time.sleep(10)
    raise RuntimeError('RPC connect failed')


def tick(client):
    return actions._year_tick(client, 30.0)


def read_section(client, name):
    return actions._read_section(client, name, timeout=60.0)


def full_state(client):
    return observe.collect(client, timeout=120.0)


def citizens(state):
    return (state.get('units') or {}).get('citizens') or []


def is_worker(c):
    return (isinstance(c, dict)
            and c.get('mood') not in INSANE_MOODS
            and c.get('mood') != BABY_MOOD)


def labors_of(c):
    if not isinstance(c, dict):
        return []
    return c.get('labors') or []


def holders(state, labors):
    return [c for c in citizens(state)
            if is_worker(c)
            and any(l in labors_of(c) for l in labors)]


def stocks_summary(state):
    st = state.get('stocks') or {}
    return {'stone': st.get('stone_units'), 'wood': st.get('wood_units'),
            'drink': st.get('drink_units'), 'food': st.get('food_units'),
            'blocks': st.get('blocks_units'),
            'citizens': len(citizens(state))}


def labor_toggle(name, labor, on):
    r = req('POST', '/v1/actions/labor',
            {'unit': name, 'labor': labor, 'on': on}, timeout=60.0)
    after = (r.get('after') or {}).get('labors') or []
    stuck = (labor in after) if on else (labor not in after)
    log({'phase': 'labor_toggle', 'unit': name, 'labor': labor,
         'on': on, 'ok': r.get('ok'), 'stuck': stuck})
    if not stuck:
        raise RuntimeError('labor toggle did not stick: '
                           + name + ' ' + labor + ' on=' + str(on))
    return r


def place(client, kind, site):
    """Place one workshop with the build action's own helpers."""
    spec = actions.WORKSHOP_CATALOG[kind]
    width, height = spec['width'], spec['height']
    site_r = actions._run_helper(
        client, 'probe_site.lua',
        {'x': site[0], 'y': site[1], 'z': site[2],
         'width': width, 'height': height,
         'from_x': None, 'from_y': None, 'from_z': None},
        timeout=60.0)
    if not site_r.get('ok', False):
        raise PlacementFailed('site read-back failed: '
                              + str(site_r.get('error')))
    if not site_r.get('free', False):
        raise PlacementFailed('site not free: '
                              + '; '.join(site_r.get('problems') or []))
    mat = None
    for mat_type in spec.get('materials') or [spec['material']]:
        probe = actions._run_helper(
            client, 'probe_material.lua', {'item_type': mat_type},
            timeout=60.0)
        if not probe.get('ok', False):
            raise PlacementFailed('material probe failed for '
                                  + str(mat_type) + ': '
                                  + str(probe.get('error')))
        if probe.get('mat_type') not in (None, -1):
            mat = probe
            break
    if mat is None:
        raise PlacementFailed('no accessible material for ' + kind)
    out = actions._helper_or_fail(
        client, 'act_build.lua',
        {'type': spec['type'], 'subtype': spec['subtype'],
         'x': site[0], 'y': site[1], 'z': site[2],
         'width': width, 'height': height,
         'mat_type': mat.get('mat_type'),
         'mat_index': mat.get('mat_index')},
        timeout=60.0)
    building_id = out['id']
    placed_mat = actions._run_helper(
        client, 'probe_bldg_mat.lua', {'building_id': building_id},
        timeout=60.0)
    if not placed_mat.get('ok', False):
        raise PlacementFailed('material read-back failed: '
                              + str(placed_mat.get('error')))
    if placed_mat.get('mat_type', -1) in (None, -1):
        raise PlacementFailed('placed with no material (mat NONE)')
    return building_id, mat


def building_by_id(client, building_id):
    cur = read_section(client, 'buildings')
    return next((b for b in cur.get('list') or []
                 if b.get('id') == building_id), None)


def observe_build(client, building_id, window_ticks):
    """Watch a pending workshop's ConstructBuilding claim and
    completion via _wait_for_paused bursts (read-safety: state is
    only ever read while paused; the daemon re-pauses the game, so
    a single unpause does not hold).

    Returns a dict with claim (or None), done, cancelled, expired,
    ticks. The claim is the first paused read that sees a worker on
    the ConstructBuilding job at the building's center.
    """
    start = tick(client)
    wall = max(900.0, window_ticks / 2.0)
    state = {'claim': None}

    def predicate():
        now = tick(client)
        b = building_by_id(client, building_id)
        if b is None:
            return {'cancelled': True,
                    'ticks': (now - start) if now is not None else None,
                    'claim': state['claim']}
        jobs = read_section(client, 'jobs').get('list') or []
        mine = [j for j in jobs
                if j.get('type') == 'ConstructBuilding'
                and j.get('pos') == b.get('center')]
        if not mine:
            return {'done': True,
                    'ticks': (now - start) if now is not None else None,
                    'claim': state['claim'], 'building': b}
        job = mine[0]
        if state['claim'] is None and job.get('worker') is not None:
            state['claim'] = {'job_id': job.get('id'),
                              'worker': job.get('worker'),
                              'tick': now,
                              'tick_offset': ((now - start)
                                            if now is not None else None),
                              'suspend': job.get('suspend')}
            log({'phase': 'claim', 'building_id': building_id,
                 'worker': state['claim']['worker'], 'tick': now,
                 'offset': state['claim']['tick_offset']})
        if now is not None and now - start >= window_ticks:
            return {'expired': True, 'ticks': now - start,
                    'claim': state['claim']}
        return None

    out = actions._wait_for_paused(client, predicate, wall, burst=2.0)
    if out is None:
        return {'expired': 'wall', 'ticks': None,
                'claim': state['claim']}
    return out


def pending_building(client, subtype):
    before = read_section(client, 'buildings')
    jobs_now = read_section(client, 'jobs')
    return actions._pending_workshop_construction(before, jobs_now,
                                                  subtype)


def make_blocks(client, mason_bldg_id, count=4):
    """Queue count ConstructBlocks (job_type 81) on the mason's
    workshop and wait for the blocks, via _wait_for_paused bursts.
    Returns blocks on hand."""
    out = actions._helper_or_fail(
        client, 'act_job.lua',
        {'building_id': mason_bldg_id, 'job_type': 81,
         'reaction_name': None, 'count': count, 'do_now': False,
         'job_items': [{'item_type': 'BOULDER', 'quantity': 1,
                        'mat_type': -1, 'mat_index': -1}]},
        timeout=60.0)
    log({'phase': 'blocks_queued', 'building_id': mason_bldg_id,
         'out': out})
    jobs = read_section(client, 'jobs').get('list') or []
    cb = [j for j in jobs if j.get('type') == 'ConstructBlocks']
    log({'phase': 'blocks_jobs', 'construct_blocks_jobs': len(cb)})
    start = tick(client)
    state = {'blocks': 0}

    def predicate():
        now = tick(client)
        st = read_section(client, 'stocks')
        blocks = st.get('blocks_units') or 0
        state['blocks'] = blocks
        if blocks >= count:
            return {'blocks': blocks,
                    'ticks': (now - start) if now is not None else None}
        if now is not None and now - start >= BLOCKS_TICKS:
            return {'blocks': blocks, 'ticks': now - start,
                    'expired': True}
        return None

    out2 = actions._wait_for_paused(client, predicate, 1200.0,
                                    burst=2.0)
    if out2 is None:
        return {'blocks': state['blocks'], 'ticks': None,
                'expired': 'wall'}
    return out2

KINDS = [
    ('carpenter', ('CARPENTER',), (92, 96, 65)),
    ('still', ('BREWER',), (90, 90, 65)),
    ('kitchen', ('COOK',), (100, 96, 65)),
    ('craftsdwarf', ('WOOD_CRAFT', 'STONE_CRAFT', 'BONE_CARVE',
                     'GLASSMAKER'), (87, 102, 65)),
    ('loom', ('WEAVER',), (88, 105, 65)),
    ('farmers', ('MILLER', 'PROCESS_PLANT'), (109, 65, 65)),
    ('butcher', ('BUTCHER',), (89, 83, 65)),
    ('tanner', ('TANNER',), (120, 71, 65)),
    ('bowyer', ('BOWYER',), (78, 100, 65)),
    ('leatherworks', ('LEATHER',), (128, 108, 65)),
    ('jeweler', ('CUT_GEM', 'ENCRUST_GEM'), (85, 75, 65)),
    ('mechanic', ('MECHANIC',), (117, 68, 65)),
    ('dyer', ('DYER',), (96, 68, 65)),
    ('mason', ('MASON',), (120, 84, 65)),
    ('ashery', ('POTASH_MAKING',), (101, 68, 65)),
    ('magmaforge', ('FORGE_WEAPON', 'FORGE_ARMOR', 'FORGE_FURNITURE',
                    'METAL_CRAFT'), (116, 71, 65)),
]
KIND_MAP = {k: (cands, site) for k, cands, site in KINDS}
ORDER = [k for k, _, _ in KINDS]


def pick_idle(client, cand, off_plan):
    """An idle sane citizen who does not hold cand (fresh proof).
    Falls back to any eligible worker, then to an original holder
    of cand (restore their labor)."""
    state = full_state(client)
    fresh = [c for c in citizens(state)
             if is_worker(c) and cand not in labors_of(c)]
    idle = [c for c in fresh if c.get('idle') is True]
    if idle:
        return idle[0], 'idle-fresh'
    nojob = [c for c in fresh if not c.get('job')]
    if nojob:
        return nojob[0], 'nojob-fresh'
    orig = [c for c in citizens(state)
            if is_worker(c) and cand in labors_of(c)]
    if orig:
        return orig[0], 'original-holder'
    return None, 'none'


def claimer_labors(client, worker_id):
    state = full_state(client)
    c = next((x for x in citizens(state)
              if x.get('id') == worker_id), None)
    if c is None:
        return None, None, None
    return c.get('name'), c.get('id'), labors_of(c)


def restore_toggles(off_plan):
    for name, _cid, labors in off_plan:
        for labor in labors:
            try:
                labor_toggle(name, labor, True)
            except Exception as exc:
                log({'phase': 'restore_failed', 'unit': name,
                     'labor': labor, 'error': str(exc)[:200]})


def run_kind(client, kind):
    cands, site = KIND_MAP[kind]
    spec = actions.WORKSHOP_CATALOG[kind]
    state = full_state(client)
    log({'phase': 'kind_start', 'kind': kind, 'candidates': cands,
         'site': site, 'stocks': stocks_summary(state)})
    off_holders = holders(state, cands)
    off_plan = [(c.get('name'), c.get('id'),
                 [l for l in labors_of(c) if l in cands])
                for c in off_holders]
    log({'phase': 'phase_a_off', 'kind': kind, 'off_plan': off_plan})
    for name, _cid, labors in off_plan:
        for labor in labors:
            labor_toggle(name, labor, False)
    state2 = full_state(client)
    still_on = holders(state2, cands)
    if still_on:
        log({'phase': 'phase_a_off_leak', 'kind': kind,
             'still_holding': [(c.get('name'), c.get('id'),
                                [l for l in labors_of(c) if l in cands])
                               for c in still_on]})
    try:
        if kind == 'ashery':
            mason_state = full_state(client)
            mason_bldg = None
            cur = read_section(client, 'buildings')
            for b in cur.get('list') or []:
                if b.get('subtype') == 'Masons':
                    mason_bldg = b.get('id')
            if mason_bldg is None:
                raise RuntimeError('ashery needs the mason workshop id, '
                                   'none built')
            log({'phase': 'blocks_pre', 'mason_bldg': mason_bldg,
                 'stone': (mason_state.get('stocks') or {}).get('stone_units')})
            res_blocks = make_blocks(client, mason_bldg, count=4)
            log({'phase': 'blocks_done', 'kind': kind, 'res': res_blocks})
            if res_blocks.get('blocks', 0) < 4:
                raise RuntimeError('blocks short: '
                                   + str(res_blocks.get('blocks')))
        pend = pending_building(client, spec['subtype'])
        if pend is not None:
            building_id = pend.get('id')
            log({'phase': 'vg34_guard', 'kind': kind,
                 'building_id': building_id,
                 'stage': pend.get('construction_stage')})
        else:
            building_id, mat = place(client, kind, site)
            log({'phase': 'placed', 'kind': kind, 'site': site,
                 'building_id': building_id,
                 'mat_type': mat.get('mat_type'),
                 'mat_index': mat.get('mat_index')})
    except Exception:
        # A placement / pre-step failure must not leak the phase-A
        # toggles off (the still placement_failed left BREWER off).
        restore_toggles(off_plan)
        raise
    res_a = observe_build(client, building_id, PHASE_A_TICKS)
    log({'phase': 'phase_a_result', 'kind': kind, 'res': res_a})
    if res_a.get('claim'):
        worker = res_a['claim']['worker']
        name, _cid, clabors = claimer_labors(client, worker)
        holds = [l for l in (clabors or []) if l in cands]
        verdict = 'vg55' if not holds else 'anomaly-holder-claimed'
        built = bool(res_a.get('done'))
        if not built and not res_a.get('cancelled'):
            res_b = observe_build(client, building_id, BUILD_TICKS)
            built = bool(res_b.get('done'))
            log({'phase': 'vg55_build_wait', 'kind': kind, 'res': res_b})
        restore_toggles(off_plan)
        result = {'phase': 'kind_result', 'kind': kind,
                  'verdict': verdict, 'building_id': building_id,
                  'claim': res_a['claim'],
                  'claimer': {'name': name, 'id': _cid,
                              'labors': clabors},
                  'claimer_holds_candidate': holds,
                  'built': built,
                  'ticks_a': res_a.get('ticks')}
        log(result)
        return result
    if res_a.get('cancelled'):
        restore_toggles(off_plan)
        result = {'phase': 'kind_result', 'kind': kind,
                  'verdict': 'cancelled', 'building_id': building_id,
                  'ticks_a': res_a.get('ticks')}
        log(result)
        return result
    for cand in cands:
        pick, how = pick_idle(client, cand, off_plan)
        log({'phase': 'phase_b_pick', 'kind': kind, 'candidate': cand,
             'pick': (pick or {}).get('name'), 'pick_id': (pick or {}).get('id'),
             'how': how})
        if pick is None:
            continue
        labor_toggle(pick.get('name'), cand, True)
        res_b = observe_build(client, building_id, PHASE_B_TICKS)
        log({'phase': 'phase_b_result', 'kind': kind, 'candidate': cand,
             'res': res_b})
        if res_b.get('claim'):
            worker = res_b['claim']['worker']
            if worker == pick.get('id'):
                built = bool(res_b.get('done'))
                if not built and not res_b.get('cancelled'):
                    res_c = observe_build(client, building_id,
                                          BUILD_TICKS)
                    built = bool(res_c.get('done'))
                    log({'phase': 'grounded_build_wait', 'kind': kind,
                         'res': res_c})
                labor_toggle(pick.get('name'), cand, False)
                restore_toggles(off_plan)
                result = {'phase': 'kind_result', 'kind': kind,
                          'verdict': 'grounded', 'labor': cand,
                          'building_id': building_id,
                          'claim': res_b['claim'],
                          'claimer': {'name': pick.get('name'),
                                      'id': pick.get('id')},
                          'built': built, 'ticks_b': res_b.get('ticks')}
                log(result)
                return result
            name, _cid, clabors = claimer_labors(client, worker)
            holds = [l for l in (clabors or []) if l in cands]
            labor_toggle(pick.get('name'), cand, False)
            restore_toggles(off_plan)
            result = {'phase': 'kind_result', 'kind': kind,
                      'verdict': 'vg55-late', 'candidate': cand,
                      'building_id': building_id,
                      'claim': res_b['claim'],
                      'claimer': {'name': name, 'id': _cid,
                                  'labors': clabors},
                      'claimer_holds_candidate': holds,
                      'built': bool(res_b.get('done')),
                      'ticks_b': res_b.get('ticks')}
            log(result)
            return result
        labor_toggle(pick.get('name'), cand, False)
    restore_toggles(off_plan)
    result = {'phase': 'kind_result', 'kind': kind,
              'verdict': 'unmapped', 'building_id': building_id,
              'ticks_a': res_a.get('ticks')}
    log(result)
    return result


def done_kinds():
    done = {}
    if OUT.exists():
        for line in OUT.read_text().splitlines():
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get('phase') == 'kind_result':
                done[obj.get('kind')] = obj.get('verdict')
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--kinds', default='all')
    ap.add_argument('--resume', action='store_true')
    args = ap.parse_args()
    if args.kinds == 'all':
        want = list(ORDER)
    else:
        want = [k.strip() for k in args.kinds.split(',') if k.strip()]
        bad = [k for k in want if k not in KIND_MAP]
        if bad:
            raise SystemExit('unknown kinds: ' + ', '.join(bad))
    done = done_kinds() if args.resume else {}
    client = connect()
    health = req('GET', '/v1/health', timeout=15.0)
    log({'phase': 'health', 'health': health})
    assert health.get('df_reachable'), 'scratch DF not reachable'
    assert req('GET', '/v1/pause', timeout=60.0)['paused'], \
        'game not paused at start'
    results = []
    for kind in want:
        if args.resume and kind in done:
            print('skip (already done):', kind, done[kind], flush=True)
            continue
        try:
            results.append(run_kind(client, kind))
        except PlacementFailed as exc:
            log({'phase': 'kind_result', 'kind': kind,
                 'verdict': 'placement_failed', 'error': str(exc)[:300]})
            results.append({'kind': kind, 'verdict': 'placement_failed'})
        except Exception as exc:
            import traceback
            traceback.print_exc()
            log({'phase': 'kind_result', 'kind': kind,
                 'verdict': 'error', 'error': str(exc)[:300]})
            results.append({'kind': kind, 'verdict': 'error'})
        try:
            actions.set_paused(client, True)
        except Exception:
            pass
        st = full_state(client)
        log({'phase': 'kind_end_stocks', 'kind': kind,
             'stocks': stocks_summary(st)})
    SUMMARY.write_text(json.dumps(
        {'results': results, 'done': done_kinds()}, indent=2) + chr(10))
    print('SUMMARY:', json.dumps(results, default=str)[:2000], flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

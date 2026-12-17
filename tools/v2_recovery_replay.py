"""Compare recovery durations at matched deployment states on development data only."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np
from scipy.integrate import solve_ivp

from rocket.dynamics import FlightDynamics
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.recovery23 import descent
from tools.rules_dataset import ROOT, digest, write_json
from tools.v2_validation import write_table

FIELDS = ('east_m', 'north_m', 'altitude_m', 'velocity_east_m_s', 'velocity_north_m_s',
          'velocity_m_s', 'axis_east', 'axis_north', 'axis_up', 'omega_east_rad_s',
          'omega_north_rad_s', 'omega_up_rad_s')


def replay(entry, record, folder):
    project = entry['project']
    if (not entry['id'].startswith('extension_') or entry['id'] != record['id']
            or digest(project) != record['input_sha256']
            or project['attitude']['physics'] != 'openrocket23'
            or project['recovery']['inflation_time_s'] or project['recovery']['main']['enabled']):
        raise ValueError('Only the locked development extension is supported')
    with (folder / entry['id'] / 'deployment-states.csv').open(encoding='utf-8-sig') as f:
        state = next(csv.DictReader(f))
    return matched_descent(entry, record, state)


def matched_descent(entry, record, state):
    """Shared replay after the caller has verified the respective input lock."""
    project = entry['project']
    if (entry['id'] != record['id'] or digest(project) != record['input_sha256']
            or project['attitude']['physics'] != 'openrocket23'
            or project['recovery']['inflation_time_s'] or project['recovery']['main']['enabled']):
        raise ValueError('Mismatched record or unsupported recovery')
    events = entry['events']
    deploy = events['RECOVERY_DEVICE_DEPLOYMENT']
    land = events['GROUND_HIT']
    t = float(state['time_s'])
    y = np.array([float(state[k]) for k in FIELDS])
    motor = build_motor(project)
    if not 0 < deploy <= t < land or y[5] > 0:
        raise ValueError(entry['id'])
    dynamics = FlightDynamics(project, motor, {}, build_models(project), (0., 0., 1.), {'primary': t})
    start = t
    early = t < motor.duration
    if early:
        q = project['solver']
        coast = solve_ivp(dynamics.evaluate, (t, motor.duration), y, method=q['method'],
                          max_step=q['max_step_s'], rtol=q['rtol'], atol=q['atol'])
        if not coast.success or min(coast.y[2]) <= 0 or coast.y[5, -1] > 0:
            raise ValueError(entry['id'])
        start, y = motor.duration, coast.y[:, -1]
    segment = descent(dynamics.evaluate, start, project['solver']['max_time_s'],
                      y, ['landing'], lambda: None)
    if not segment.t_events[0]:
        raise ArithmeticError(entry['id'])
    # When the engine logs deployment at the next accepted step, do not charge
    # its event-to-state delay to the replayed interval. Report both clocks.
    full = float(record['t_land']) - float(record['t_dep']) - (land - deploy)
    matched = segment.t[-1] - land
    return dict(id=entry['id'], configuration=entry['configuration'], drag_mode=entry['drag_mode'],
                tumble='TUMBLE' in events or 'TUMBLING' in events, early=early, log_delay_s=t-deploy,
                ref_duration_s=land-deploy, matched_interval_s=land-t,
                full_delta_s=full, matched_delta_s=matched, full_outside=abs(full) >= .05,
                matched_outside=abs(matched) >= .05)


def describe(rows):
    summary = {'n': len(rows), 'max_log_delay_s': max(r['log_delay_s'] for r in rows)}
    for src in ('full', 'matched'):
        a = np.abs([r[src+'_delta_s'] for r in rows])
        summary[src] = dict(outside=int((a >= .05).sum()), median=float(np.median(a)),
                            p95=float(np.percentile(a, 95)), maximum=float(a.max()))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    with (ROOT/'validation/v2_release/development.csv').open(encoding='utf-8-sig') as f:
        baseline = {r['id']: r for r in csv.DictReader(f) if r['id'].startswith('extension_')}
    entries = json.loads((args.archive/'extension.json').read_text(encoding='utf-8'))
    if len(entries) != 360 or len(baseline) != 360 or {e['id'] for e in entries} != set(baseline):
        raise ValueError('Incomplete or duplicated development inputs')
    rows = [replay(e, baseline[e['id']], args.archive / 'extension_reference') for e in entries]
    summary = {'all': describe(rows)}
    for name in ('tumble', 'drag_mode', 'early'):
        for key in sorted({r[name] for r in rows}):
            summary[name+'='+str(key)] = describe([r for r in rows if r[name] == key])
    args.out.mkdir(exist_ok=True, parents=True)
    write_table(args.out/'development_replay.csv', rows)
    write_json(args.out/'development_replay.json', summary)
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()


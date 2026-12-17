"""Deterministic cross-machine flight tests. No reference or holdout access."""
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import argparse
import hashlib
import json
import math
import platform
from pathlib import Path

import numpy as np

from rocket.kernel import integrate_flight,FlightStatus
from rocket.project import default_project,validate_project
from rocket.motor import build_motor
from tools.rules_dataset import digest
from tools.v2_validation import write_table

SEED=2026121608


def fixture(i, profile='mixed'):
    rng=np.random.default_rng(np.random.SeedSequence([SEED,i,47]))
    u=rng.uniform
    p=default_project()
    p['attitude'].update(mode='B',physics='openrocket23' if i%2 else 'standard')
    b=p['body']
    b.update(diameter_m=u(.045,.06),nose_shape=('conical','parabolic','ellipsoid')[i%3],
             nose_length_m=u(.12,.18),fin_count=3+i//2%2,fin_span_m=u(.052,.084),
             drag_model='geometry' if i%7==0 else 'constant')
    if i%4<2:
        b.update(transition_position_m=.4,transition_length_m=.09,aft_diameter_m=.85*b['diameter_m'])
    for part in b['parts']:part['mass_kg']*=u(.94,1.06)
    p['launch'].update(rail_length_m=0. if i%11==0 else u(.4,5.),rail_tilt_deg=u(0,4.),
                        rail_azimuth_deg=u(0,360.))
    p['wind'].update(mode='constant',speed_m_s=u(0.,7.),direction_deg=u(0.,360.),
                     gust_enabled=i%10==3,seed=SEED+i)
    p['recovery'].update(delay_s=u(.2,.8),inflation_time_s=0. if i%3 else .5)
    if i%23==0:p['solver']['max_time_s']=4.
    if i%17==0:p['recovery']['mode']='none'
    if profile=='standard-gust':
        p['attitude']['physics']='standard'
        p['wind']['gust_enabled']=True
    elif profile!='mixed':
        raise ValueError('Unknown test profile')
    validate_project(p)
    return p


def check(i, *, detailed=False, profile='mixed'):
    p=fixture(i, profile)
    f=integrate_flight(p,build_motor(p),environment={'skip_risk':True},retain_samples=True)
    payload=json.dumps(f,allow_nan=False,sort_keys=detailed,default=lambda v:v.item())
    events=f['events']
    seq=[e['time_s'] for e in events]
    assert seq==sorted(seq) and seq[0]==0
    assert f['status'] in {s.value for s in FlightStatus}
    info=f['summary']
    ev={e['event']:e['time_s'] for e in events}
    assert len(events)==len(ev)
    if f['status']=='landed':
        assert ev['liftoff']<ev['apogee']<ev['landing'] and info['apogee_m']>0.
        assert abs(f['samples'][-1]['altitude_m'])<1.e-7 and f['east_m'] is not None
        assert math.isclose(ev['landing'],info['flight_time_s'])
        if 'deployment' in ev:assert ev['apogee']<=ev['deployment']<ev['landing']
    else:
        assert f['status']=='truncated' and math.isclose(info['flight_time_s'],p['solver']['max_time_s'])
        assert 'landing' not in ev and f['east_m'] is None
    result = dict(index=i,project_hash=digest(p),body_hash=digest(p['body']),physics=p['attitude']['physics'],
                status=f['status'],apogee_m=info['apogee_m'],time_s=info['flight_time_s'],
                east_m=f['east_m'],north_m=f['north_m'],order='/'.join(ev))
    if detailed:
        result['result_sha256'] = hashlib.sha256(payload.encode()).hexdigest()
    return result


def run(i, detailed=False, profile='mixed'):
    try:return check(i,detailed=detailed,profile=profile)
    except Exception as err:
        return dict(index=i,error=type(err).__name__+' '+str(err))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('output',type=Path)
    parser.add_argument('--size',type=int,default=1000)
    parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--detailed',action='store_true',help='Hash the complete serialized flight, including all samples')
    parser.add_argument('--profile',choices=('mixed','standard-gust'),default='mixed')
    parser.add_argument('--checkpoint',type=Path,help='Write a diagnostic JSON line for each finished input')
    args=parser.parse_args()
    from concurrent.futures import as_completed
    from contextlib import nullcontext
    stream = args.checkpoint.open('x', encoding='utf-8') if args.checkpoint else nullcontext()
    with stream as cache, ProcessPoolExecutor(args.workers) as pool:
        rows=[]
        jobs=[pool.submit(run,i,args.detailed,args.profile) for i in range(args.size)]
        for future in as_completed(jobs):
            row = future.result()
            rows.append(row)
            if cache:
                print(json.dumps(row,allow_nan=False),file=cache,flush=True)
            if len(rows)%50==0:print('Completed',len(rows),flush=True)
        rows.sort(key=lambda r:r['index'])
    errors=[r for r in rows if 'error' in r]
    complete=[r for r in rows if 'error' not in r]
    summary=dict(os=platform.platform(),seed=SEED,attempted=len(rows),errors=errors,
                 distinct=len({r['body_hash'] for r in complete}),counts=Counter(r['status'] for r in complete))
    if args.profile!='mixed':
        summary['profile']=args.profile
    print(str(summary)[:450])
    args.output.with_suffix('.json').write_text(json.dumps(summary,indent=2))
    if complete:write_table(args.output,complete)
    if errors or summary['distinct']!=args.size:raise SystemExit(1)


if __name__=='__main__':main()

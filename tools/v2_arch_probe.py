"""Numerical stress control on the gust slice of the 1,000 synthetic fixtures.

No holdout, scores or input changes. The production solution is returned
unchanged. Only the offline diagnostic repeats the last stepper on a fixed mesh.
"""
import argparse
import hashlib
import json
import math
import platform
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest.mock import patch

import numpy as np

from rocket import recovery23
from rocket.kernel import integrate_flight
from rocket.models import build_models
from rocket.motor import build_motor
from tools.v2_invariants import fixture
from tools.v2_parity import read
from tools.rules_dataset import digest, write_json
from tools.v2_validation import write_table


def fixed_mesh(rhs, start, end, state, interval):
    # Same local update and end-event interpolation as the 23.09 adapter,
    # replacing only the feedback from acceleration changes into step size.
    y = state[:6].copy()
    t = start
    while t < end:
        a = np.asarray(rhs(t,np.concatenate((y,state[6:])))[3:6])
        dt = min(interval,end-t)
        if y[2]+dt*(y[5]+.5*dt*a[2]) <= 0:
            root = math.sqrt(max(0.,y[5]**2-2*a[2]*y[2]))
            dt = 2*y[2]/(root-y[5])
            xy = y[:2]+dt*(y[3:5]+.5*dt*a[:2])
            return [float(xy[0]),float(xy[1]),t+dt]
        y[:3] += dt*(y[3:6]+.5*dt*a)
        y[3:6] += dt*a
        t += dt
    raise ValueError('Missing end of comparison interval')


def probe(i):
    p = fixture(i)
    assert p['wind']['gust_enabled']
    wind = np.asarray(build_models(p).wind.gusts,dtype='<f8')
    original = recovery23.descent
    row = dict(index=i, project_hash=digest(p), gust_sha256=hashlib.sha256(wind.tobytes()).hexdigest(),
               gusts=wind.tolist(), interval=None)

    def observe(rhs,start,end,state,names,check):
        if row['interval'] is not None:
            raise ValueError('More than one final segment')
        solution = original(rhs,start,end,state,names,check)
        row['interval'] = dict(start=start,state=state[:6].tolist(),
                               steps=np.diff(solution.t).tolist(),
                               fixed50=fixed_mesh(rhs,start,end,state,.05),
                               fixed25=fixed_mesh(rhs,start,end,state,.025))
        return solution

    with patch.object(recovery23,'descent',observe):
        f = integrate_flight(p,build_motor(p),environment={'skip_risk':True},retain_samples=True)
    row.update(status=f['status'],end=[f['east_m'],f['north_m'],f['summary']['flight_time_s']])
    return row


def check_case(r,source):
    x=source[r['index']]
    if r['project_hash']!=x['project_hash'] or r['status']!=x['status']:
        raise ValueError('Different project or status')
    target = [float(x[k]) if x[k] else None for k in ('east_m','north_m','time_s')]
    if target!=r['end']:
        raise ValueError(('The instrumented run differs from the original',r['index']))


def capture(out,source,workers):
    cases = [i for i in range(1000) if fixture(i)['wind']['gust_enabled']]
    with ProcessPoolExecutor(workers) as pool:
        rows = list(pool.map(probe,cases))
    table = read(source)
    for r in rows:
        check_case(r,table)
    write_json(out,dict(platform=platform.platform(),rows=rows))


def paired(a,b):
    if (a['index'],a['project_hash'],a['status'])!=(b['index'],b['project_hash'],b['status']):
        raise ValueError('Nonmatching probes')
    x,y=a['interval'],b['interval']
    row = dict(index=a['index'],status=a['status'],has_segment=x is not None,
               wind_equal=a['gust_sha256']==b['gust_sha256'],
               max_wind_diff=float(np.max(np.abs(np.subtract(a['gusts'],b['gusts'])))),
               initial_dt_s=None,initial_position_m=None,initial_speed_m_s=None,
               arm_steps=None,x86_steps=None,first_mesh_difference_s=None,
               original_m=None,original_s=None,fixed50_m=None,fixed50_s=None,
               fixed25_m=None,fixed25_s=None,arm_50_vs_25_m=None,arm_25_vs_original_m=None)
    if (x is None)!=(y is None):
        raise ValueError('Different phases')
    def compare(key,v,w):
        row[key+'_m']=math.dist(v[:2],w[:2])
        row[key+'_s']=abs(v[2]-w[2])
    if a['status']=='landed':
        compare('original',a['end'],b['end'])
    if x is not None:
        row.update(initial_dt_s=abs(x['start']-y['start']),
                   initial_position_m=math.dist(x['state'][:3],y['state'][:3]),
                   initial_speed_m_s=math.dist(x['state'][3:],y['state'][3:]),
                   arm_steps=len(x['steps']),x86_steps=len(y['steps']))
        elapsed=0.
        for u,v in zip(x['steps'],y['steps']):
            if abs(u-v)>.001:
                row['first_mesh_difference_s']=elapsed
                break
            elapsed+=u
        for key in ('fixed50','fixed25'):
            compare(key,x[key],y[key])
        row['arm_50_vs_25_m']=math.dist(x['fixed50'][:2],x['fixed25'][:2])
        row['arm_25_vs_original_m']=math.dist(x['fixed25'][:2],a['end'][:2])
    return row


def summarize(rows):
    segments=[r for r in rows if r['has_segment']]
    def metrics(k):
        v=[r[k] for r in rows if r[k] is not None]
        return dict(n=len(v),median=float(np.median(v)),maximum=max(v),over_1e_3=sum(y>.001 for y in v))
    return dict(n=len(rows), with_segment=len(segments),wind_identical=sum(r['wind_equal'] for r in rows),
                mesh_changes=sum(r['first_mesh_difference_s'] is not None for r in segments),
                **{k:metrics(k) for k in ('max_wind_diff','initial_dt_s','initial_position_m',
                    'initial_speed_m_s','original_m','original_s','fixed50_m','fixed50_s',
                    'fixed25_m','fixed25_s','arm_50_vs_25_m','arm_25_vs_original_m')})


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--workers',type=int,default=2)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--capture',type=Path,metavar='DETAILED_CSV')
    mode.add_argument('--pair',nargs=2,type=Path,metavar=('ARM_JSON','X86_JSON'))
    args=parser.parse_args()
    if args.capture:
        capture(args.output,args.capture,args.workers)
    else:
        a,b=[json.loads(p.read_text(encoding='utf-8')) for p in args.pair]
        data=[paired(x,y) for x,y in zip(a['rows'],b['rows'],strict=True)]
        assert len(data)==100 and len({r['index'] for r in data})==100
        write_table(args.output.with_suffix('.csv'),data)
        write_json(args.output,dict(profiles=[a['platform'],b['platform']],**summarize(data)))

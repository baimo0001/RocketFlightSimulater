"""Diagnostic only. Compare identical stored x86 inputs along the last segment.

For the fully deployed, unpowered fixtures only, the axis drops out of the
accelerations. Reject the reconstruction unless all native endpoints match.
"""
import argparse
import gzip
import json
import math
from pathlib import Path
import platform
import numpy as np

from rocket.dynamics import FlightDynamics
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.recovery23 import descent
from tools.rules_dataset import digest,write_json
from tools.v2_invariants import fixture
from tools.v2_parity import read
from tools.v2_validation import write_table


def model(row):
    p = fixture(row['index'])
    assert digest(p)==row['project_hash']
    env = {'skip_risk':True}
    models = build_models(p,env)
    motor = build_motor(p)
    assert len(models.recovery.chutes)==1 and row['entry'][0]>=motor.duration
    assert row['entry'][0]>models.recovery.chutes[0].inflation_time_s
    dyn = FlightDynamics(p,motor,env,models,(0.,0.,1.),{'primary':0.})
    return dyn,p['solver']['max_time_s']


def run(dyn,end,entry,record=None):
    trace = []
    def rhs(t,y):
        f = dyn.evaluate(t,y)
        if record is not None:
            j=len(trace)
            if j>=len(record):
                raise ValueError('Recorded acceleration sequence exhausted')
            f = (*f[:3],*record[j][7:10],*f[6:])
        trace.append([float(t),*y[:6].tolist(),*f[3:6]])
        return f
    y = np.array([*entry[1:],0.,0.,1.,0.,0.,0.])
    solution = descent(rhs,entry[0],end,y,['landing'],lambda:None)
    assert solution.t_events[0]
    return trace,solution.y[:2,-1].tolist()+[float(solution.t[-1])]


def components(dyn,r):
    t,*state = r[:7]
    val = dyn.evaluate(t,(*state,0.,0.,1.,0.,0.,0.),details=True)
    return [*dyn.models.wind.velocity(t,state[:3]),val['air'].density,val['speed'],
            val['mass'].mass_kg,val['cda'],dyn.models.atmosphere.gravity(dyn.p['launch']['altitude_m']+state[2])]


def capture(data,path):
    assert data['arch']==platform.machine()
    trace = {}
    for r in data['rows']:
        if not r['entry']:
            continue
        dyn,end = model(r)
        steps,result = run(dyn,end,r['entry'])
        if result!=r['end']:
            raise ValueError((r['index'],result,r['end']))
        trace[str(r['index'])]=[s+components(dyn,s) for s in steps]
    assert len(trace)==90
    with gzip.open(path,'wt',encoding='utf8') as f:
        json.dump(trace,f,allow_nan=False)


def compare(data,local,path,out):
    assert data['arch']!=platform.machine()==local['arch']
    trace = json.loads(gzip.decompress(path.read_bytes()))
    transfers = {int(r['index']):r for r in read(out.parent/'transfer.csv')
                 if r['clock_position_velocity']=='111'}
    rows = []
    for src,dst in zip(data['rows'],local['rows'],strict=True):
        if not src['entry']:
            continue
        i = src['index']
        dyn,end = model(dst)
        assert run(dyn,end,dst['entry'])[1]==dst['end']
        ref = trace[str(i)]
        actual,result = run(dyn,end,src['entry'])
        assert math.dist(result[:2],src['end'][:2])==float(transfers[i]['vs_other_m'])
        assert abs(result[2]-src['end'][2])==float(transfers[i]['vs_other_s'])
        diff = []
        for r in ref:
            force = dyn.evaluate(r[0],(*r[1:7],0.,0.,1.,0.,0.,0.))[3:6]
            diff.append([math.dist(force,r[7:10]),*np.abs(np.subtract(components(dyn,r),r[10:]))])
        a = np.asarray(diff)
        first = next((j for j,(x,y) in enumerate(zip(actual,ref)) if x!=y[:10]),None)
        cause = ('none' if first is None else
                 'acceleration' if actual[first][:7]==ref[first][:7] else 'state_or_clock')
        # Replay the reference acceleration sequence with the local update algebra.
        # This control is meaningful only while every step input stays identical.
        try:
            replay,endpoint = run(dyn,end,src['entry'],ref)
            identical = (endpoint==src['end'] and replay==[r[:10] for r in ref])
        except ValueError:
            identical = False
        fields = ('accel','wind_e','wind_n','wind_u','density','speed','mass','cda','gravity')
        mismatch = a[:,0] > 0
        wind = np.any(a[:,1:4]>0,axis=1)
        air = (a[:,4]>0) | (a[:,8]>0)
        rows.append(dict(index=i,states=len(ref),other_steps=len(actual),first_change=first,
                    accel_with_wind=int((mismatch & wind).sum()),
                    accel_with_air_only=int((mismatch & air & ~wind).sum()),
                    accel_unexplained=int((mismatch & ~wind & ~air).sum()),
                    first_field=cause,forced_identical=identical,
                    sensitive=float(transfers[i]['vs_other_m'])>.001,
                    **{k+'_unequal':int((a[:,j]!=0).sum()) for j,k in enumerate(fields)},
                    **{k+'_maximum':float(a[:,j].max()) for j,k in enumerate(fields)}))
    assert len(rows)==90
    write_table(out.with_suffix('.csv'),rows)
    summary=dict(post_hoc=True,reference=data['arch'],host=local['arch'],n=len(rows),
        states=sum(r['states'] for r in rows),forced_identical=sum(r['forced_identical'] for r in rows),
        first_difference={k:sum(r['first_field']==k for r in rows) for k in ('acceleration','state_or_clock','none')},
        sources={k:sum(r[k] for r in rows) for k in ('accel_with_wind','accel_with_air_only','accel_unexplained')},
        mismatch={k:dict(states=sum(r[k+'_unequal'] for r in rows),
                          cases=sum(r[k+'_unequal']>0 for r in rows),
                          maximum=max(r[k+'_maximum'] for r in rows)) for k in fields})
    write_json(out,summary)


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('trace',type=Path)
    p.add_argument('--local',type=Path)
    p.add_argument('--out',type=Path)
    args=p.parse_args()
    data=json.loads(args.source.read_text(encoding='utf8'))
    if args.local:
        compare(data,json.loads(args.local.read_text(encoding='utf8')),args.trace,args.out)
    else:
        capture(data,args.trace)

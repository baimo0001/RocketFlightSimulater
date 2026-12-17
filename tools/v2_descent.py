"""Replay the vertical component of the archived no-wind deployment states."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np
from scipy.integrate import solve_ivp

from rocket.dynamics import FlightDynamics
from rocket.models import build_models
from rocket.motor import build_motor
from tools.rail_comparison import read_trace, ref_events


def rows(archive, traces):
    cases, curves = [], []
    for path in sorted(traces.glob('main_*_0')):
        key = path.name
        original = archive/'zero'/key
        p = json.loads((archive/'archive'/'inputs'/(key+'_app.json')).read_text())
        assert p['wind']['speed_m_s'] == 0 and not p['wind']['gust_enabled']
        assert p['recovery']['inflation_time_s'] == 0
        events = ref_events(original)
        app = json.loads((original/'app-events.json').read_text())
        d = read_trace(path, 'deployment-states.csv')[0]
        a = read_trace(path, 'states.csv')
        a = a[a[:, 0] >= d[0]-1.e-9]
        # The deployment event may lie between two step boundaries.
        assert abs(a[-1,0]-events['GROUND_HIT'])<1.e-7 and abs(a[0,0]-d[0])<1.e-7
        t, z, vz = d[0], d[3], d[6]
        intervals = a[:,0]-t
        total = app['landing']-events['GROUND_HIT']
        offset = app['deployment']-events['RECOVERY_DEVICE_DEPLOYMENT']
        r = dict(id=key, time_total_diff_s=total, deployment_diff_s=offset,
                 own_descent_diff_s=total-offset, ref_state_t_s=t, ref_z_m=z,
                 ref_vz_m_s=vz, ref_duration_s=intervals[-1], log_delay_s=t-events['RECOVERY_DEVICE_DEPLOYMENT'])
        results = {}
        for mode in ('body_chute','chute_only'):
            dyn = FlightDynamics(p, build_motor(p), {}, build_models(p), (0.,0.,1.), {'primary':t})
            if mode=='chute_only':
                dyn.scale=0.  # removes only the airframe term in the deployed branch
            def rhs(dt,state):
                h,v = state
                y=(0.,0.,h,0.,0.,v,0.,0.,1.,0.,0.,0.)
                return v,dyn.evaluate(t+dt,y,False)[5]
            def ground(dt,state):
                return state[0]
            ground.terminal=True
            ground.direction=-1
            sol=solve_ivp(rhs,(0.,180.),(z,vz),method='DOP853',dense_output=True,
                          events=ground,rtol=1.e-10,atol=1.e-11,max_step=.2)
            assert sol.status==1
            r[mode+'_duration_diff_s']=sol.t[-1]-intervals[-1]
            r[mode+'_final_vz_diff_m_s']=sol.y[1,-1]-a[-1,6]
            results[mode]=sol
        for ti,vi in zip(intervals,a[:,6]):
            if any(ti>sol.t[-1] for sol in results.values()):break
            curves.append(dict(id=key,elapsed_s=ti,ref_vz_m_s=vi,
                               **{m+'_vz_m_s':s.sol(ti)[1] for m,s in results.items()}))
        cases.append(r)
    return cases,curves


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('archive','traces','out'):
        parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args()
    cases,curves=rows(args.archive,args.traces)
    assert len(cases)==50
    for name,series in [('A1_50',cases),('A1_vz',curves)]:
        with (args.out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as stream:
            wr=csv.DictWriter(stream,fieldnames=list(series[0]))
            wr.writeheader()
            wr.writerows(series)
    for k in cases[0]:
        if 'diff' in k:
            s=np.array([r[k] for r in cases])
            print(k,s.mean(),s.min(),s.max(),np.percentile(abs(s),95))


if __name__=='__main__':
    main()

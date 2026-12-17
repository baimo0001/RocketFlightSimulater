"""Complete the matched crossflow x whole-damping comparison. No product defaults change."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import json
from pathlib import Path
from unittest.mock import patch
import numpy as np
from rocket.dynamics import FlightDynamics
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from tools.rail_coefficients import csvfile,sha,require,HERE
from tools.rail_factorial import compatibility,load_grid,PILOT
from tools.rail_study import differences
from tools.rail_manifest import runtime


def no_cross_damping(multiplier):
    # Reuse precisely the old D-only evaluator with the unwrapped B airframe.
    # The original study initializer intentionally requires positive body lift.
    class Plain(compatibility('100',multiplier)):
        def __init__(self,*args):
            FlightDynamics.__init__(self,*args)
            require(self.mode=='B' and self.angular and self.angular.force==self.angular.moment==0.
                    and self.angular.variant=='both' and not self.p['body']['crossflow_enabled'],'plain B')
            self.diam=self.p['body']['diameter_m']
            self.p=dict(self.p,attitude=dict(self.p['attitude'],pitch_damping_factor=0.,jet_damping_factor=0.))
            self.wind=self.models.wind.velocity(0.,(0.,0.,0.))
    return Plain


def prior(out):
    stamp=json.loads((out/'运行记录.json').read_text())
    require(sha(out/'全因子1600次.csv')==stamp['output_sha256'],'previous table changed')
    for f,h in stamp['inputs'].items():
        require(sha(HERE.parent/f)==h,'previous source changed',f)
    with (out/'全因子1600次.csv').open(encoding='utf-8-sig') as stream:
        lookup={(r['id'],r['mode'][-3:]):r for r in csv.DictReader(stream)}
    require(len(lookup)==1600,'coverage')
    return lookup


def run(one):
    key,base,path,k,refhash=one
    p=json.loads(path.read_bytes())
    with patch('rocket.kernel.FlightDynamics',no_cross_damping(k)):
        flight=integrate_flight(p,build_motor(p),{'skip_risk':True})
    ev={v['event']:v['time_s'] for v in flight['events']}
    s=flight['summary']
    t=[ev[q] for q in ('rail_exit','burnout','apogee','deployment','landing')]
    require(flight['status']=='landed' and all(x<y for x,y in zip(t,t[1:])) and
            s['max_rotation_step_period_fraction']<=.0500001,key,'integration')
    ref={q:base['ref_'+q] for q in ('east_m','north_m','apogee_m')}
    h,e,n=s['apogee_m'],flight['east_m'],flight['north_m']
    vals=differences(h,e,n,ref,p['wind']['direction_deg'])
    return dict(id=key,config=key.split('_')[1],rail_m=base['rail_m'],wind_m_s=base['wind_m_s'],
                angle_deg=base['proxy_deg'],east_m=e,north_m=n,apogee_m=h,**vals,
                pct=100*vals['along_error_m']/vals['reference_radius_m'],
                t_exit=t[0],t_burnout=t[1],t_apogee=t[2],t_deploy=t[3],t_land=t[4],
                exit_dt_s=abs(t[0]-base['app_exit_s']),exit_dv_m_s=abs(s['rail_exit_speed_m_s']-base['app_speed_m_s']),
                max_rotation_step_period_fraction=s['max_rotation_step_period_fraction'],
                input_sha=sha(path),reference_sha=refhash)


def complete(ex,old,out,workers):
    oldrows=prior(old)
    items=load_grid(ex,old)
    jobs=[]
    for key,(base,other,cross,k,rhash) in items.items():
        app=cross.parent/(key+'_app.json')
        orig=json.loads(app.read_bytes())
        changed=json.loads(cross.read_bytes())
        changed['body']['crossflow_enabled']=False
        require(sha(app)==base['input_sha256'] and orig==changed and not orig['body']['crossflow_enabled'],key)
        for c in ('000','100','111'):
            r=oldrows[key,c]
            require(r['reference_hash']==rhash and r['input_hash']==other['input_sha256'] and
                    float(r['base_pct'])==base['along_pct'],key)
        jobs.append((key,base,app,k,rhash))
    print('Inputs verified',len(jobs),flush=True)
    out.mkdir(exist_ok=True,parents=True)
    results=[]
    with ProcessPoolExecutor(workers) as pool:
        for r in pool.map(run,jobs):
            results.append(r)
            if len(results)%50==0:print('Completed',len(results),flush=True)
    csvfile(out/'无横流参考阻尼.csv',results)
    paired=[]
    for r in results:
        key=r['id']
        base,other,path,k,rhash=items[key]
        a,b,c,d=base['along_pct'],r['pct'],other['along_pct'],float(oldrows[key,'100']['along_pct'])
        expect=a+d-c
        paired.append(dict(id=key,config=r['config'],rail_m=r['rail_m'],wind_m_s=r['wind_m_s'],angle_deg=r['angle_deg'],
            noX_L=a,noX_D=b,X_L=c,X_D=d,expected_noX_D=expect,observed_minus_prediction_pp=b-expect,
            D_without_X_pp=b-a,D_with_X_pp=d-c,cross_with_L_pp=c-a,cross_with_D_pp=d-b,
            interaction_pp=(d-c)-(b-a)))
    csvfile(out/'横流阻尼配对.csv',paired)
    meta=dict(software=runtime(),script_sha=sha(Path(__file__)),previous_sha=sha(old/'全因子1600次.csv'),
              n=len(results),max_period_fraction=max(r['max_rotation_step_period_fraction'] for r in results),
              max_exit_dt=max(r['exit_dt_s'] for r in results),max_exit_dv=max(r['exit_dv_m_s'] for r in results))
    (out/'补跑校验.json').write_text(json.dumps(meta,indent=2))
    for l,h in [(0,12),(12,20),(0,20),(20,60)]:
        g=[r for r in paired if l<=r['angle_deg']<h]
        print(l,h,len(g),{k:np.round(np.mean([r[k] for r in g]),5) for k in list(paired[0])[5:]},flush=True)
    print(meta)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ('ex','old','out'):parser.add_argument('--'+k,type=Path,required=True)
    parser.add_argument('--workers',type=int,default=5)
    complete(**vars(parser.parse_args()))


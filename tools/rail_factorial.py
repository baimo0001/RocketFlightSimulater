"""Three independent compatibility switches for the 200 archived teaching cases.
Scoped to a process worker. Does not write user projects or change product defaults.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import nullcontext
import csv
from datetime import datetime, timezone
from itertools import product
import json
import math
from pathlib import Path
from unittest.mock import patch
import numpy as np

from rocket.attitude import AngularLoads
from rocket.dynamics import FlightDynamics
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from tools.rail_analysis import main_rows, read
from tools.rail_coefficients import require, csvfile, sha, HERE
from tools.rail_manifest import runtime
from tools.rail_study import differences, STUDY
from tools.rules_dataset import digest

CODES=tuple(''.join(i) for i in product('01',repeat=3))
PILOT=('main_01_04_8','main_03_60_2','main_44_60_6','main_54_10_8')
LIMIT=math.radians(20.)
GATE=math.radians(45.)


def gate_factor(mach,alpha):
    return (mach/.05)**2 if mach<.05 and alpha>GATE else 1.


def pitch_damp(multiplier,rate,speed,tip_cm,transverse):
    if transverse<.001 or speed<=0. or rate==0.:
        return 0.
    return math.copysign(min(max(tip_cm,0.),multiplier*(rate/speed)**2),rate)


class MatchedLoads(AngularLoads):
    """Keep the production nose and fin slopes. F changes the angle law only."""
    def __init__(self,source,fin):
        self.__dict__.update(vars(source))
        self.clipped=fin
        self.original_strength=source.force

    def load(self,a,cd,cg):
        axial,cn,pitch=super().load(a,cd,cg)
        if self.clipped:
            delta=self.fin*(min(a,LIMIT)-math.sin(a)*math.cos(a))
            cn+=delta
            pitch+=delta*(self.fin_x-cg)
        return axial,cn,pitch


def compatibility(code,multiplier):
    require(code in CODES and multiplier>0,code)
    d,f,m=(s=='1' for s in code)
    if code=='000':
        return FlightDynamics

    class Study(FlightDynamics):
        def __init__(self,*args):
            super().__init__(*args)
            require(self.angular and self.mode=='B' and self.angular.force>0 and self.angular.variant=='both','fixture')
            self.diam=self.p['body']['diameter_m']
            self.angular=MatchedLoads(self.angular,f)
            if m:
                # Mach & alpha are those of this RHS, including coast. Hold the
                # local branch fixed for the kernel's within-branch tangent.
                coeffs=self.aero.coeffs
                def gated(mach,reynolds,alpha,powered=False):
                    k=self.angular.original_strength*gate_factor(mach,alpha)
                    self.angular.force=self.angular.moment=k
                    return coeffs(mach,reynolds,alpha,powered=powered)
                self.aero.coeffs=gated
            if d:
                # Switch the whole damping law. No additional jet term in OR 23.09.
                self.p=dict(self.p,attitude=dict(self.p['attitude'],pitch_damping_factor=0.,jet_damping_factor=0.))
                self.wind=self.models.wind.velocity(0.,(0.,0.,0.))

        def evaluate(self,t,y,on_rail=False,details=False):
            if not d or on_rail or any(t>=at-1.e-10 for at in self.deployments.values()):
                return super().evaluate(t,y,on_rail,details)
            rec=super().evaluate(t,y,False,True)
            ax,ay,az=rec['axis']
            vx,vy,vz=(float(y[j+3])-self.wind[j] for j in range(3))
            nx,ny,nz=ay*vz-az*vy,az*vx-ax*vz,ax*vy-ay*vx
            norm=math.sqrt(nx*nx+ny*ny+nz*nz)
            coeff=0.
            if norm>=.001:
                wx,wy,wz=rec['omega']
                rate=(nx*wx+ny*wy+nz*wz)/norm
                mass=rec['mass']
                qsd=rec['q']*self.area*self.diam
                # Reference caps the damping coefficient before the CG shift.
                tip=rec['pitch_moment_nm']/qsd+rec['cn']*mass.cg_m/self.diam
                coeff=pitch_damp(multiplier,rate,rec['speed'],tip,norm)
                scale=coeff*qsd/(mass.inertia_kg_m2*norm)
                deriv=rec['derivative']
                rec['derivative']=deriv[:9]+(deriv[9]-scale*nx,deriv[10]-scale*ny,deriv[11]-scale*nz)
            if details:
                # No fictitious equivalent linear damping ratio in the report.
                rec['damping_ratio']=None
                rec['study_damping_cm']=coeff
                return rec
            return rec['derivative']
    return Study


def load_grid(ex,out):
    with (out/'质量与惯量逐工况.csv').open(encoding='utf-8-sig') as stream:
        meta={r['id']:r for r in csv.DictReader(stream)}
    audit=json.loads((out/'质量与惯量校验.json').read_text())
    require(sha(out/'质量与惯量逐工况.csv')==audit['grid_sha'],'mass audit drift')
    arc=ex/'archive'
    require(sha(arc/'manifest.csv')==audit['manifest'],'manifest')
    with (arc/'manifest.csv').open() as stream:
        inputs={(r['id'],r['model']):r for r in csv.DictReader(stream)}
    cross={r['id']:r for r in read('cross')}
    cases={}
    for row in main_rows():
        if not row['wind_m_s']:continue
        key=row['id']
        ref=inputs[key,'or']
        other=cross[key]
        require(all(row[k]==other[k] for k in ('ref_east_m','ref_north_m','ref_apogee_m')),key,'reference mismatch')
        path=arc/'inputs'/inputs[key,'cross']['input']
        require(sha(path)==other['input_sha256']==inputs[key,'cross']['input_sha256'],key,'project mismatch')
        require(sha(arc/'inputs'/ref['input'])==ref['input_sha256'],key,'input mismatch')
        p=json.loads(path.read_bytes())
        require(p['body']['crossflow_enabled'] and p['wind']['mode']=='constant' and
                not p['wind']['gust_enabled'] and p['launch']['rail_tilt_deg']==0. and
                p['body']['drag_model']=='constant' and row['reference_radius_m']>5,key,'unexpected fixture')
        cases[key]=(row,other,path,float(meta[key]['or_multiplier']),ref['input_sha256'])
    require(len(cases)==200 and len(meta)==200 and set(PILOT)<=cases.keys(),'grid')
    return cases


def run(job):
    (b,cross,file,k,or_hash),code,cache,stamp=job
    key=b['id']
    dir=cache/code
    dest=dir/(key+'.json')
    if dest.exists():
        value=json.loads(dest.read_text())
        require(value['experiment_hash']==stamp,key,'stale')
        require(value['path_hash']==sha(dir/(key+'.npz')),key,'trace mismatch')
        return value
    start=datetime.now(timezone.utc).isoformat()
    p=json.loads(file.read_bytes())
    cls=compatibility(code,k)
    with patch('rocket.kernel.FlightDynamics',cls) if code!='000' else nullcontext():
        flight=integrate_flight(p,build_motor(p),{'skip_risk':True})
    require(flight['status']=='landed',key,code,flight['status'])
    s=flight['summary']
    ev={e['event']:e['time_s'] for e in flight['events']}
    times=[ev[e] for e in ('rail_exit','burnout','apogee','deployment','landing')]
    require(all(x<y for x,y in zip(times,times[1:])) and s['max_rotation_step_period_fraction']<=.0500001,
            key,code,'time or step')
    h=s['apogee_m']
    east,north=flight['east_m'],flight['north_m']
    ref={name:b['ref_'+name] for name in ('east_m','north_m','apogee_m')}
    diff=differences(h,east,north,ref,p['wind']['direction_deg'])
    bias=100*diff['along_error_m']/diff['reference_radius_m']
    repro=math.hypot(east-cross['east_m'],north-cross['north_m'])
    if code=='000':
        require(repro<1.e-7 and abs(h-cross['apogee_m'])<1.e-7,key,'reproduction',repro)
    fields=['time_s','east_m','north_m','altitude_m','velocity_east_m_s','velocity_north_m_s',
            'velocity_m_s','alpha_deg','mach','cn','pitch_moment_nm','dynamic_pressure_pa']
    path=np.array([[r[name] for name in fields] for r in flight['samples']])
    require(np.isfinite(path).all(),key,code,'non-finite')
    np.savez(dir/(key+'.npz'),states=path,fields=fields)
    t=path[:,0]
    free=(t>=times[0]-1.e-10)&(t<times[3]-1.e-10)
    gate=free&(path[:,8]<.05)&(path[:,7]>45)
    clipped=free&(path[:,7]>20)
    low=gate&(t<times[1])
    record=dict(id=key,config=key.split('_')[1],mode='DFM_'+code,D=int(code[0]),F=int(code[1]),M=int(code[2]),
        rail_m=b['rail_m'],wind_m_s=b['wind_m_s'],alpha_exit_deg=b['proxy_deg'],v_exit_m_s=s['rail_exit_speed_m_s'],
        base_pct=b['along_pct'],archive_cross_pct=cross['along_pct'],along_pct=bias,abs_pct=abs(bias),
        east_m=east,north_m=north,apogee_m=h,ref_east_m=ref['east_m'],ref_north_m=ref['north_m'],
        ref_apogee_m=ref['apogee_m'],**diff,vs_existing_cross_m=repro,vs_existing_cross_h_m=h-cross['apogee_m'],
        t_exit=times[0],t_burnout=times[1],t_apogee=times[2],t_deploy=times[3],t_land=times[4],
        samples=len(t),gate_boost_n=int(low.sum()),gate_coast_n=int(gate.sum()-low.sum()),
        fin_boost_n=int((clipped&(t<times[1])).sum()),fin_coast_n=int((clipped&(t>=times[1])).sum()),
        early_max_alpha_deg=path[free&(t<times[1]),7].max(),
        rotation_step_fraction=s['max_rotation_step_period_fraction'],nfev=int(flight['nfev']),
        input_hash=cross['input_sha256'],reference_hash=or_hash,experiment_hash=stamp,
        path_hash=sha(dir/(key+'.npz')),started_utc=start)
    record={k:v.item() if isinstance(v,np.generic) else v for k,v in record.items()}
    dest.with_suffix('.tmp').write_text(json.dumps(record,allow_nan=False))
    dest.with_suffix('.tmp').replace(dest)
    return record


def experiment(ex,out,cache,workers,pilot):
    inputs=load_grid(ex,out)
    stampfiles=[HERE/'rail_factorial.py',HERE/'RailReferenceAudit.java',HERE/'rail_mass_audit.py',STUDY/'cross.csv',
                *sorted((HERE.parent/'rocket').glob('*.py'))]
    inputs_hash={str(s.relative_to(HERE.parent)):sha(s) for s in stampfiles}
    audit=json.loads((out/'质量与惯量校验.json').read_text())
    stamp=digest([inputs_hash,audit['manifest'],audit['grid_sha']])
    info=dict(inputs=inputs_hash,experiment_hash=stamp,reference=audit['environment'],software=runtime(),
              system='B / crossflow / matched constant Cd',variants=list(CODES),workers=workers,
              started_utc=datetime.now(timezone.utc).isoformat(),cached_OR=True)
    for code in CODES:
        (cache/code).mkdir(exist_ok=True,parents=True)
    pilot_file=cache/'pilot.json'
    if not pilot:
        require(pilot_file.exists() and json.loads(pilot_file.read_text())['experiment_hash']==stamp,'pilot needed')
    keys=PILOT if pilot else list(inputs)
    jobs=[(inputs[key],code,cache,stamp) for key in keys for code in CODES]
    bag=[]
    with ProcessPoolExecutor(workers) as pool:
        tasks=[pool.submit(run,job) for job in jobs]
        for f in as_completed(tasks):
            r=f.result()
            bag.append(r)
            if len(bag)%80==0 or (pilot and len(bag)%8==0):
                print(datetime.now().isoformat(timespec='seconds'),len(bag),len(jobs),flush=True)
    bag.sort(key=lambda r:(r['id'],r['mode']))
    require({(r['id'],r['mode']) for r in bag}==set(product(keys,['DFM_'+c for c in CODES])),'coverage')
    info.update(first_run_utc=min(r['started_utc'] for r in bag),completed_utc=datetime.now(timezone.utc).isoformat(),
                landed=len(bag),max_step_fraction=max(r['rotation_step_fraction'] for r in bag))
    if pilot:
        csvfile(cache/'pilot.csv',bag)
        pilot_file.write_text(json.dumps(info,indent=2))
        for key in keys:
            print(key,[(r['mode'][-3:], round(r['along_pct'],3)) for r in bag if r['id']==key])
    else:
        csvfile(out/'全因子1600次.csv',bag)
        info['output_sha256']=sha(out/'全因子1600次.csv')
        (out/'运行记录.json').write_text(json.dumps(info,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('ex','out','cache'):
        parser.add_argument('--'+name,required=True,type=Path)
    parser.add_argument('--workers',type=int,default=5)
    parser.add_argument('--pilot',action='store_true')
    opt=parser.parse_args()
    experiment(opt.ex.resolve(),opt.out.resolve(),opt.cache.resolve(),opt.workers,opt.pilot)


"""Independent joint synthetic coverage for the local apogee inverse.

Generate 500 independent nuisance draws with full forward trajectories.
Use common physical draws across the four noise levels. The nominal inverse
uses a precomputed 1-D response and the production uncertainty propagator.
This validates neither a full curve fit nor real-flight calibration.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import numpy as np
from scipy.interpolate import PchipInterpolator
from scipy.ndimage import median_filter
from rocket.dispersion import draw_parameter,parameter_preset
from rocket.kernel import integrate_flight
from rocket.project import load_project
from rocket.motor import build_motor
from rocket.uncertainty import local_apogee,peak_bias,inverse_uncertainty,estimate_noise
from tools.rules_dataset import ROOT,write_json

K=1.3
N=500
SEED=2026121647
P=load_project(ROOT/'examples/end_to_end/project_A.json')
PARAMS=[s for s in parameter_preset(P) if s['name'] in ('thrust_factor','mass_factor','cg_shift_m')]
SIGMA=(.02,.08,.3,1.)


def run(k,env,t=None):
    p=dict(P,body=dict(P['body'],drag_scale=float(k)))
    f=integrate_flight(p,build_motor(p),dict(env,skip_risk=True),retain_samples=False,
                       ascent_only=t is None,observation_times=t)
    assert f['status'] in ('landed','apogee')
    return f


def record(job):
    idx,env=job
    t=np.arange(-2000,1600)*.01
    flight=run(K,env,t)
    summary=flight['summary']
    h=np.asarray(flight['observed_heights_m'])
    center=summary['apogee_time_s']
    assert 1.<center<t[-1]-1.
    cut=t<=center+1.5
    t,h=t[cut],h[cut]
    results=[]
    for j,sd in enumerate(SIGMA):
        rng=np.random.default_rng(np.random.SeedSequence([SEED,idx,j,1]))
        y=h+rng.normal(0.,sd,len(h))
        noise=estimate_noise(t,y)['sigma_m']
        peak=t[median_filter(y,size=5).argmax()]
        _,estimate,a,b=local_apogee(t,y,peak,noise,rng,2048)
        results.append((estimate,a,b))
    return results


def main():
    p=argparse.ArgumentParser()
    p.add_argument('output',type=Path)
    p.add_argument('--workers',type=int,default=3)
    args=p.parse_args()
    columns={s['name']:draw_parameter(s,np.random.default_rng(np.random.SeedSequence([SEED,j])),N)
             for j,s in enumerate(PARAMS)}
    jobs=[(i,{k:float(v[i]) for k,v in columns.items()}) for i in range(N)]
    knots=np.linspace(.05,5.,51)
    curves={}
    environments=[{}]
    for spec in PARAMS:
        environments.extend([{spec['name']:spec['mean']+sign*spec['sigma']} for sign in (-1,1)])
    for env in environments:
        heights=np.array([run(k,env)['summary']['apogee_m'] for k in knots])
        curves[tuple(env.items())]=PchipInterpolator(knots,heights,extrapolate=False)
        if not env:inverse=PchipInterpolator(heights[::-1],knots[::-1],extrapolate=False)
    def response(k,env):
        return np.array([curves[tuple(env.items())](k)])
    t=np.arange(-2000,1600)*.01
    base=run(K,{},t)
    bias=[peak_bias(t,base['observed_heights_m'],base['summary']['apogee_m'],
                    base['summary']['apogee_time_s'],sd) for sd in SIGMA]
    bins=[[] for _ in SIGMA]
    with ProcessPoolExecutor(args.workers) as pool:
        for i,trial in enumerate(pool.map(record,jobs,chunksize=3)):
            for j,(height,measurement,peak) in enumerate(trial):
                k=float(inverse(height-bias[j]))
                if not np.isfinite(k) or not knots[0]<k-.001<k+.001<knots[-1]:
                    bins[j].append((0,None))
                    continue
                rng=np.random.default_rng(np.random.SeedSequence([SEED,i,j,2]))
                result=inverse_uncertainty(k,response,k-.001,k+.001,SIGMA[j],(measurement,peak),
                    np.ones(1),rng,len(peak),PARAMS,5)
                low,high=result['k_ci95']
                bins[j].append((int(low<=K<=high),result['k_std']))
            if i%50==0:print(i,flush=True)
    rows=[]
    for s,trial in zip(SIGMA,bins):
        std=[x[1] for x in trial if x[1] is not None]
        rows.append(dict(sigma_m=s,n=len(trial),hits=sum(x[0] for x in trial),
                         coverage=sum(x[0] for x in trial)/len(trial),outside=N-len(std),
                         min_sigma_k=min(std),median_sigma_k=float(np.median(std))))
    print(rows)
    write_json(args.output,dict(seed=SEED,k=K,parameters=PARAMS,rows=rows))


if __name__=='__main__':main()

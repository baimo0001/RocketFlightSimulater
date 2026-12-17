"""G0 calibration on wind logs only. Project defaults and holdout inputs are untouched."""
import argparse
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import subprocess

import numpy as np
from scipy.signal import lfilter
from scipy.integrate import trapezoid

from rocket.models import build_models
from rocket.wind import ProfileWind
from tools.rail_study import GUST_CONFIGS, STUDY, stream_seed

DT = .05
COUNT = 36000
LIMITS = {'sd':.05,'integral_s':.10}


def sequence(nr, j, tau, n):
    rng = np.random.default_rng(np.random.SeedSequence([nr,j,1]))
    noise = rng.standard_normal(n)
    decay = math.exp(-DT/tau)
    noise[1:] *= math.sqrt(-math.expm1(-2*DT/tau))
    return lfilter([1.],[1.,-decay],noise)


def gust_models(e):
    p = e['project']
    w = p['wind']
    angle = math.radians(w['direction_deg'])
    along = -math.sin(angle),-math.cos(angle)
    speed = w['speed_m_s']
    sigma = w['gust_fraction']*speed
    # Compare a single longitudinal OU component to the OR scalar wind speed.
    # A two-component OU field has a different direction distribution.
    model = ProfileWind(speed*along[0],speed*along[1],shear_exponent=0.,gust_step_s=DT)
    unit = sequence(e['number'],e['replicate'],e['tau_s'],int(p['solver']['max_time_s']/DT)+2)
    model.gusts = tuple((float(sigma*z*along[0]),float(sigma*z*along[1])) for z in unit)
    return replace(build_models(p),wind=model)


def wind_stats(paths):
    """Pool autocovariances within realizations, integrate ACF to its first zero."""
    n = paths.shape[1]
    centered = paths-paths.mean(axis=1,keepdims=True)
    power = abs(np.fft.rfft(centered,n=2*n,axis=1))**2
    acov = np.fft.irfft(power.mean(axis=0),n=2*n)[:n]/np.arange(n,0,-1)
    rho = acov/acov[0]
    zeros = np.flatnonzero(rho<=0)
    if not len(zeros) or zeros[0]>=n//3:
        raise ValueError('Wind log too short to estimate integral time')
    k = int(zeros[0])
    f = rho[k-1]/(rho[k-1]-rho[k])
    integral = DT*(trapezoid(rho[:k])+.5*f*rho[k-1])
    return dict(mean=float(paths.mean()),sd=float(math.sqrt(acov[0])),integral_s=float(integral),
                first_zero_s=float((k-1+f)*DT))


def g0(folder, jar, classes, out=STUDY):
    folder.mkdir(parents=True,exist_ok=True)
    out.mkdir(parents=True,exist_ok=True)
    def streams(offset):
        return [(nr,offset+j) for nr in GUST_CONFIGS for j in range(5)]
    def pink(offset,scale):
        path = folder/f'pink_{offset}.bin'
        args = ['java','-cp',os.pathsep.join(map(str,(classes,jar))),'RailWindLog',
                str(path),str(COUNT),str(DT),str(scale)]
        args.extend(str(stream_seed(nr,j,2)) for nr,j in streams(offset))
        subprocess.run(args,check=True,timeout=120)
        return np.fromfile(path,dtype='>f8').reshape(-1,COUNT)-10.
    def ou(offset,tau):
        return np.stack([sequence(nr,j,tau,COUNT) for nr,j in streams(offset)])
    train = pink(100,1.)
    target = wind_stats(train)
    tau = target['integral_s']
    scale = 1./target['sd']
    # Correct discrete interpolation / estimator error on independent wind logs.
    for _ in range(3):
        measured = wind_stats(ou(100,tau))
        tau *= target['integral_s']/measured['integral_s']
    valid_app,valid_ref = ou(0,tau),pink(0,scale)
    np.savez_compressed(folder/'wind_logs.npz',training_or=train,training_ou=ou(100,tau),
                        evaluation_or=valid_ref,evaluation_ou=valid_app,streams=streams(0),dt=DT)
    def check(n):
        app,ref = wind_stats(valid_app[:,:n]),wind_stats(valid_ref[:,:n])
        delta = {k:app[k]/ref[k]-1 for k in LIMITS}
        return dict(ou=app,pink=ref,delta=delta,
                    passed=all(abs(delta[k])<=LIMITS[k] for k in LIMITS))
    result = dict(tau_s=tau,scale=scale,raw_or=target,dt_s=DT,count=COUNT,limits=LIMITS,
                  validation=check(COUNT),first_60s=check(1200))
    (out/'g0.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print(json.dumps(result,indent=2))
    if not result['validation']['passed']:
        raise ValueError('G0 not established')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for k in ('folder','jar','classes'):
        parser.add_argument('--'+k,type=Path,required=True)
    g0(**vars(parser.parse_args()))

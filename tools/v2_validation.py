"""Rebuild comparison-profile observations. The prospective run uses a separate freeze."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.risk import BASE, features
from tools.rules_dataset import digest
from tools.validation_design import load,vector_labels


def observation(entry):
    p=entry['project']
    p['attitude']['physics']='openrocket23'
    f=integrate_flight(p,build_motor(p),environment={'skip_risk':True},retain_samples=False)
    if f['status']!='landed':
        raise ValueError((entry['id'],f['status']))
    s=f['summary']
    ref=entry['reference']
    wind=p['wind']
    label=vector_labels(s['apogee_m'],f['east_m'],f['north_m'],ref,wind['direction_deg'])
    radius=label['reference_radius_m']
    values=features(s,{})
    return dict(id=entry['id'],configuration=entry['configuration'],drag_mode=entry['drag_mode'],
        transition=p['body']['transition_length_m']>0,nose=p['body']['nose_shape'],
        fins=p['body']['fin_count'],seed=wind['seed'],input_sha256=digest(p),
        rail_m=p['launch']['rail_length_m'],tilt_deg=p['launch']['rail_tilt_deg'],
        wind_m_s=wind['speed_m_s'],from_deg=wind['direction_deg'],gust_fraction=wind['gust_fraction'],
        apogee_m=s['apogee_m'],east_m=f['east_m'],north_m=f['north_m'],max_mach=s['max_mach'],
        max_q_pa=s['max_dynamic_pressure_pa'],duration_5_s=s['alpha_over_5_duration_s'],
        ref_apogee_m=ref['apogee_m'],ref_east_m=ref['east_m'],ref_north_m=ref['north_m'],
        vector_pct=100*label['vector_error_m']/radius if radius else None,
        along_pct=100*label['along_error_m']/radius if radius else None,
        height_pct=100*label['apogee_error_fraction'],
        t_dep=s['deployment_time_s'],t_land=s['flight_time_s'],**label,**{k:values[k] for k in BASE})


def write_table(path,rows):
    with path.open('w',encoding='utf-8-sig',newline='') as handle:
        writer=csv.DictWriter(handle,list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def calculate(entries,cache,workers):
    cache.mkdir(exist_ok=True,parents=True)
    todo=[r for r in entries if not (cache/(r['id']+'.json')).exists()]
    with ProcessPoolExecutor(workers) as pool:
        for i,r in enumerate(pool.map(observation,todo)):
            (cache/(r['id']+'.json')).write_text(json.dumps(r,allow_nan=False))
            if i%20==0:print(i+1,len(todo),flush=True)
    return [json.loads((cache/(r['id']+'.json')).read_text()) for r in entries]


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('--workers',type=int,default=4)
    args=parser.parse_args()
    rows=calculate(load('development'),args.folder/'train_cache',args.workers)
    write_table(args.folder/'development.csv',rows)
    for k in ('apogee_5','landing_10','height_pct','vector_pct'):
        x=[r[k] for r in rows]
        print(k,sum(x) if type(x[0]) is bool else np.percentile(x,[50,95,100]))

"""Regenerate the v3 features without looking at any external labels."""
import argparse
import copy
from concurrent.futures import ProcessPoolExecutor
import csv
import json
from pathlib import Path
import math
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.risk import features,difference
from tools.rules_dataset import write_json,digest,verify_fingerprint
from tools.validation_design import design,DEST,load,vector_labels


def simulate(entry):
    project=entry['project']
    motor=build_motor(project)
    def one(mode,cross):
        p=copy.deepcopy(project)
        p['attitude']['mode']=mode
        p['body']['crossflow_enabled']=cross
        f=integrate_flight(p,motor,environment={'skip_risk':True},retain_samples=False)
        if f['status']!='landed':raise ValueError((entry['id'],mode,cross,f['status']))
        return f
    nominal=one('B',False)
    s=nominal['summary']
    wind=project['wind']
    l=project['launch']
    diffs=difference(nominal,one('A',False),'attitude')|difference(nominal,one('B',True),'cross')
    row=dict(id=entry['id'],configuration=entry['configuration'],geometry=entry['geometry'],seed=entry['seed'],
             input_sha256=digest(entry),drag_mode=entry['drag_mode'],wind_m_s=wind['speed_m_s'],
             from_deg=wind['direction_deg'],gust_fraction=wind['gust_fraction'],tilt_deg=l['rail_tilt_deg'],
             azimuth_deg=l['rail_azimuth_deg'],rail_m=l['rail_length_m'],east_m=nominal['east_m'],
             north_m=nominal['north_m'],apogee_m=s['apogee_m'],max_mach=s['max_mach'],max_q_pa=s['max_dynamic_pressure_pa'],
             duration_5_s=s['alpha_over_5_duration_s'],max_alpha_all_deg=s['max_alpha_all_deg'],
             **features(s,diffs))
    if any(v is None or isinstance(v,float) and not math.isfinite(v) for v in row.values()):
        raise ValueError(('Unassessed observation',row))
    return row


def join(name,rows):
    entries=load(name)
    paired=[]
    for x,e in zip(rows,entries,strict=True):
        ref=e.pop('reference')
        if digest(e)!=x['input_sha256']:raise ValueError('Mismatched observation')
        labels=vector_labels(x['apogee_m'],x['east_m'],x['north_m'],ref,x['from_deg'])
        paired.append(dict(**x,reference_east_m=ref['east_m'],reference_north_m=ref['north_m'],
                           reference_apogee_m=ref['apogee_m'],**labels))
    return paired


def generate(name,workers,cache):
    if name=='holdout':verify_fingerprint(json.loads((DEST/'frozen.json').read_text()))
    entries=design(name)
    cache.mkdir(exist_ok=True,parents=True)
    todo=[e for e in entries if not (cache/(e['id']+'.json')).exists()]
    with ProcessPoolExecutor(workers) as pool:
        for i,row in enumerate(pool.map(simulate,todo),1):
            write_json(cache/(row['id']+'.json'),row)
            if i%20==0:print(i,len(todo),flush=True)
    return [json.loads((cache/(e['id']+'.json')).read_text()) for e in entries]


def table(path,rows):
    path.parent.mkdir(exist_ok=True,parents=True)
    with path.open('w',encoding='utf8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('name',choices=['development','holdout'])
    parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--cache',type=Path,required=True)
    parser.add_argument('--simulate-only',action='store_true')
    parser.add_argument('--output',type=Path)
    opts=parser.parse_args()
    rows=generate(opts.name,opts.workers,opts.cache)
    if not opts.simulate_only:
        destination=opts.output or DEST/(opts.name+'.csv')
        if destination.exists() and not opts.output:raise FileExistsError(destination)
        table(destination,join(opts.name,rows))

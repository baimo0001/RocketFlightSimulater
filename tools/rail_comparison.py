"""Paired baseline / existing crossflow option and exit diagnostics in ENU."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
import csv
import json
from functools import partial
import math
from pathlib import Path
import numpy as np

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from tools.rail_study import (cases, stage_of, differences, read_reference, digest,
                              DEST, STUDY, indexed, study_properties)
from tools.review_features import table

STATE = ('time_s','east_m','north_m','altitude_m','velocity_east_m_s','velocity_north_m_s',
         'velocity_m_s','axis_east','axis_north','axis_up','alpha_deg','normal_force_n',
         'pitch_moment_nm','signed_axial','dynamic_pressure_pa','mach','cg_m','reynolds','thrust_n','cn')


def ref_events(path):
    with (path/'events.csv').open() as stream:
        return {r['event']:float(r['time_s']) for r in csv.DictReader(stream)}


def read_trace(path, name):
    return np.loadtxt(path/name,delimiter=',',skiprows=1,ndmin=2)


def departure(path, ref):
    states = read_trace(path, 'states.csv')
    ev = ref_events(path)
    exit_s = ev['LAUNCHROD']
    i = int(np.argmin(abs(states[:,0]-exit_s)))
    pos, vel, axis = np.split(states[i,1:10],3)
    speed = np.linalg.norm(vel)
    if abs(states[i,0]-exit_s)>1e-8 or abs(speed-ref['launch_rod_speed_m_s'])>1e-7:
        raise ValueError(('Exit state mismatch',path,exit_s,speed))
    # Branch event at first time step after crossing. Also compare at exact travel.
    guide = states[:i+1,1:4] @ states[0,7:10]
    length = ref['effective_rail_m']
    if not guide[-2]<=length+1e-8 or not guide[-1]>=length-1e-8:
        raise ValueError(('Travel not bracketed',path,guide[-2:],length))
    ratio = (length-guide[-2])/(guide[-1]-guide[-2])
    at_length = states[i-1]+ratio*(states[i]-states[i-1])
    return dict(ref_exit_s=exit_s, ref_speed_m_s=speed,
                ref_pitch_deg=math.degrees(math.asin(np.clip(axis[2],-1,1))), ref_rail_m=length,
                overrun_mm=1000*(guide[-1]-length), ref_at_length_s=at_length[0],
                ref_at_length_m_s=np.linalg.norm(at_length[4:7]))



def simulate(e, folder, cross=False):
    key = e['id']
    path = folder / stage_of(e) / key
    p = deepcopy(e['project'])
    if (path/'input.properties').read_text()!=study_properties(e):
        raise ValueError(('Stale reference input', key))
    ref = read_reference(e,path)['reference']
    wind, launch = p['wind'], p['launch']
    p['body']['crossflow_enabled'] = cross
    p['solver']['output_step_s'] = .01
    attr = 'cross' if cross else 'app'
    from tools.rail_manifest import log_input
    log_input(path,attr,project=p)
    kwargs = {}
    if e['kind']=='gust':
        from tools.rail_study import verified_gust
        from tools.rail_gust import gust_models
        e=dict(e,tau_s=verified_gust()['tau_s'])
        kwargs['models'] = gust_models(e)
    f = integrate_flight(p,build_motor(p),{'skip_risk':True},**kwargs)
    if f['status']!='landed':
        raise ValueError((key,attr,f['status']))
    s = f['summary']
    ev = {v['event']:v['time_s'] for v in f['events']}
    t = ev['rail_exit']
    arr = np.array([[r[k] for k in STATE] for r in f['samples']
                    if t-1.e-9<=r['time_s']<=t+3.03 or r['time_s'] in ev.values()])
    np.save(path/(attr+'.npy'),arr)
    (path/(attr+'-events.json')).write_text(json.dumps(ev))
    state = arr[np.argmin(abs(arr[:,0]-t))]
    pitch = math.degrees(math.asin(np.clip(state[9],-1,1)))
    v = s['rail_exit_speed_m_s']
    row = dict(id=key,configuration=e['configuration'],source=e['source'],kind=e['kind'],
               source_excess=e['excess'],input_sha256=digest(p),solver=attr,
               drag_mode=e['drag_mode'],rail_m=launch['rail_length_m'],wind_m_s=wind['speed_m_s'],
               from_deg=wind['direction_deg'],tilt_deg=launch['rail_tilt_deg'],azimuth_deg=launch['rail_azimuth_deg'],
               seed=wind['seed'],replicate=e.get('replicate',0),app_exit_s=t,app_speed_m_s=v,app_pitch_deg=pitch,
               exit_alpha_deg=s['rail_exit_alpha_deg'],proxy_deg=math.degrees(math.atan2(wind['speed_m_s'],v)),
               east_m=f['east_m'],north_m=f['north_m'],apogee_m=s['apogee_m'],
               ref_east_m=ref['east_m'],ref_north_m=ref['north_m'],ref_apogee_m=ref['apogee_m'],
               **departure(path,ref))
    if e['kind']=='gust':
        return row  # Unpaired distributions only.
    row.update(exit_dt_ms=1000*(t-row['ref_exit_s']),exit_dt_pct=100*(t/row['ref_exit_s']-1),
               exact_dt_ms=1000*(t-row['ref_at_length_s']),exit_dv_pct=100*(v/row['ref_speed_m_s']-1),
               exact_dv_pct=100*(v/row['ref_at_length_m_s']-1),pitch_delta_deg=pitch-row['ref_pitch_deg'],
               ref_proxy_deg=math.degrees(math.atan2(wind['speed_m_s'],row['ref_speed_m_s'])),
               **differences(s['apogee_m'],f['east_m'],f['north_m'],ref,wind['direction_deg']))
    row['along_pct'] = (100*row['along_error_m']/row['reference_radius_m']
                        if row['reference_radius_m']>5. and wind['speed_m_s']>0 else None)
    if e['kind']=='repeat':
        old = indexed(DEST/'holdout.csv')[key]
        for source, prefix, prefix0 in (('app','',''),('ref','ref_','reference_')):
            def delta(k):
                return row[prefix+k]-float(old[prefix0+k])
            row[source+'_repeat_m'] = math.hypot(delta('east_m'),delta('north_m'))
            row[source+'_repeat_height_pct'] = abs(100*delta('apogee_m')/float(old[prefix0+'apogee_m']))
    return row


def gate(stage, rows):
    if stage=='repeat':
        return len(rows)==10 and all(r[k+'_repeat_m']<=1. and r[k+'_repeat_height_pct']<=.1
                                     for k in ('app','ref') for r in rows)
    if stage=='zero':
        return len(rows)==50 and all(abs(r['height_bias_pct'])<=1 and r['vector_error_m']<=2 for r in rows)
    if stage in ('corners','main'):
        return len(rows)==(4 if stage=='corners' else 196) and all(
            abs(r['exit_dt_pct'])<=3 and abs(r['exit_dv_pct'])<=3 for r in rows)
    return True


def compare(stage, folder, workers, out):
    sample = stage if stage in ('repeat','gust') else 'grid'
    entries = [e for e in cases(sample) if (e['kind']=='main' if stage=='cross' else stage_of(e)==stage)]
    with ProcessPoolExecutor(workers) as pool:
        results = []
        for r in pool.map(partial(simulate,folder=folder,cross=stage=='cross'),entries):
            results.append(r)
            if len(results)%25==0:
                print(stage,len(results),flush=True)
    table(out/(stage+'.csv'),results)
    for k in ('app_repeat_m','ref_repeat_m','app_repeat_height_pct','ref_repeat_height_pct',
              'exit_dt_pct','exit_dv_pct','height_bias_pct','vector_error_m','pitch_delta_deg'):
        if k in results[0]:
            print(k, max(abs(r[k]) for r in results))
    if not gate(stage,results):
        raise ValueError(('Stopped at failed gate',stage))
    print('completed',stage,len(results))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('stage',choices=['repeat','zero','corners','main','cross','slices','gust'])
    parser.add_argument('--folder',type=Path,required=True)
    parser.add_argument('--out',type=Path,default=STUDY)
    parser.add_argument('--workers',type=int,default=4)
    compare(**vars(parser.parse_args()))

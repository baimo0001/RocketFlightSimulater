"""Reproduce time-domain checks for every >1 pp B-mode regression."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import subprocess
import numpy as np
from tools.paired_review import OUTPUT
from tools.rules_dataset import DATA
from tools.review_features import table
from tools.validate_configuration_matrix import reference_properties
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.models import build_models


def selected():
    with (OUTPUT/'paired.csv').open() as f:
        paired={(r['id'],r['variant']):r for r in csv.DictReader(f) if r['mode']=='B'}
    for name in ('training','prospective'):
        for e in json.loads((DATA/(name+'_inputs.json')).read_text())['rows']:
            def worse(k):return float(paired[e['id'],'both'][k])-float(paired[e['id'],'base'][k])>1.
            if worse('vector') or worse('apogee'):yield e


def export(entries,folder,jar,classes):
    files=[]
    for e in entries:
        path=folder/e['id']
        path.mkdir(exist_ok=True,parents=True)
        props=path/'input.properties'
        props.write_text(reference_properties(e['project'],e['drag_mode']=='matched',e['wind_m_s']))
        files.append(f'{props}\t{path}')
    index=folder/'index.txt'
    index.write_text('\n'.join(files))
    with (folder/'replay.log').open('w') as out:
        subprocess.run(['java','-Xmx512m','-Djava.awt.headless=true','-Dfile.encoding=UTF-8',
                        '-Djava.util.prefs.userRoot='+str(folder/'prefs'),'--add-opens=java.base/java.lang=ALL-UNNAMED',
                        '-cp',os.pathsep.join(map(str,(classes,jar))),'OpenRocketReference','--batch',str(index)],
                        stdout=subprocess.DEVNULL,stderr=out,timeout=500,check=True)


def compare(e,folder):
    path=folder/e['id']
    with (path/'events.csv').open() as f:events={r['event']:float(r['time_s']) for r in csv.DictReader(f)}
    with (path/'summary.csv').open() as f:ref={k:float(v) for k,v in next(csv.DictReader(f)).items()}
    raw=np.genfromtxt(path/'trajectory.csv',delimiter=',',names=True)
    p=e['project']
    p['solver']['output_step_s']=.01
    p['body']['crossflow_enabled']=True
    p['attitude']['mode']='B'
    f=integrate_flight(p,build_motor(p))
    launch=p['launch']
    atm=build_models(p).atmosphere
    ts=np.array([s['time_s'] for s in f['samples']])
    exit_time=next(a['time_s'] for a in f['events'] if a['event']=='rail_exit')
    start=max(exit_time,events.get('LAUNCHROD',0.))
    end=min(f['summary']['apogee_time_s'],events['APOGEE'])
    raw=raw[(raw['time_s']>=start)&(raw['time_s']<=end)]
    t=raw['time_s']
    diameter=p['body']['diameter_m']
    pressure=np.array([atm.at(launch['altitude_m']+z).pressure for z in raw['altitude_m']])
    qarea=.7*pressure*raw['mach']**2*math.pi*diameter**2/4
    def our(k):return np.interp(t,ts,[s[k] for s in f['samples']])
    values={'alpha_deg':(our('alpha_deg'),np.degrees(raw['alpha_rad']),.1),
            'normal_n':(abs(our('normal_force_n')),abs(raw['cn']*qarea),.05),
            'moment_nm':(abs(our('pitch_moment_nm')),abs(raw['cm']*qarea*diameter),.005),
            'lateral_m':(np.hypot(our('east_m'),our('north_m')),np.hypot(raw['east_m'],raw['north_m']),.05)}
    row=dict(id=e['id'],configuration=e['configuration'],exit_app_s=exit_time,exit_ref_s=events.get('LAUNCHROD'),
             effective_rail_m=ref['effective_rail_m'],rail_delta_m=ref['effective_rail_m']-launch['rail_length_m'],
             azimuth_deg=p['wind']['direction_deg'],tilt_deg=launch['rail_tilt_deg'],altitude_m=launch['altitude_m'],
             site_pressure_pa=atm.at(launch['altitude_m']).pressure,ref_apogee_delta_m=ref['apogee_m']-e['reference']['apogee_m'],
             ref_drift_delta_m=ref['distance_m']-e['reference']['distance_m'])
    columns={'time_s':t}
    for key,(a,b,threshold) in values.items():
        d=abs(a-b)
        crossings=t[d>threshold]
        row[key+'_first_s']=float(crossings[0]) if len(crossings) else None
        row[key+'_rms']=float(np.sqrt(np.nanmean(d*d))) if np.isfinite(d).any() else None
        columns['app_'+key]=a
        columns['ref_'+key]=b
    np.savetxt(path/'aligned.csv',np.array(list(columns.values())).T,delimiter=',',header=','.join(columns),comments='')
    return row


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for key in ('folder','jar','classes'):parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    entries=list(selected())
    print('regressions',len(entries),flush=True)
    export(entries,**vars(args))
    table(OUTPUT/'trace_differences.csv',[compare(e,args.folder) for e in entries])

"""Measure model-choice notices on the two development cohorts, never the holdout.

Use the archived compatible/native-damping solution matched by project hash.
The other three model/damping combinations share the exact same motor and wind.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
import csv
import gzip
import json
from pathlib import Path

from rocket.kernel import integrate_flight
from rocket.model_sensitivity import pair
from rocket.motor import build_motor
from tools.rules_dataset import digest
from tools.v2_audit import ARCHIVE
from tools.v2_validation import write_table
from tools.validation_design import load


def jobs():
    rows=load('development')+json.loads(gzip.decompress((ARCHIVE/'extension.json.gz').read_bytes()))
    with (ARCHIVE/'development.csv').open(encoding='utf-8-sig',newline='') as stream:
        saved=list(csv.DictReader(stream))
    if len(rows)!=720 or len({r['configuration'] for r in rows})!=120:
        raise ValueError('Expected 120 development groups')
    for case,ref in zip(rows,saved,strict=True):
        project=deepcopy(case['project'])
        project['attitude']['physics']='openrocket23'
        if (case['id']!=ref['id'] or digest(project)!=ref['input_sha256'] or
            not case['id'].startswith(('development_','extension_')) or project['attitude']['mode']!='B'
            or project['body'].get('crossflow_enabled')):
            raise ValueError('Development row mismatch')
        yield project,ref


def one(job):
    project,ref=job
    motor=build_motor(project)
    def run(mode,law=None):
        settings=dict(project,attitude=dict(project['attitude'],physics=mode))
        return integrate_flight(settings,motor,dict(skip_risk=True,**({'aero_damping':law} if law else {})),
                                retain_samples=False)
    compatible=dict(status='landed',east_m=float(ref['east_m']),north_m=float(ref['north_m']),
                    summary=dict(apogee_m=float(ref['apogee_m'])))
    # Fail closed on platform mismatch before mixing archived and new values.
    if ref['id'].endswith(('_01_1','_31_4','_60_6')):
        check=run('openrocket23')
        if (check['status']!='landed' or
            max(abs(check[k]-compatible[k]) for k in ('east_m','north_m'))>1.e-6 or
            abs(check['summary']['apogee_m']-compatible['summary']['apogee_m'])>1.e-6):
            raise ValueError('Archive check failed: '+ref['id'])
    standard=run('standard')
    sd=run('standard','reference')
    cd=run('openrocket23','linear')
    row=dict(id=ref['id'],configuration=ref['configuration'],configuration_group=ref['id'].split('_')[0],
        drag_mode=ref['drag_mode'],compatible_sha256=ref['input_sha256'],
        rail_exit_alpha_deg=standard['summary'].get('rail_exit_alpha_deg'),
        compat_angle_deg=float(ref['rail_exit_alpha_deg']),standard_status=standard['status'],
        alternate_standard_status=sd['status'],alternate_compatible_status=cd['status'])
    for key,f in [('standard',standard),('compatible',compatible),('sd',sd),('cd',cd)]:
        row[key+'_apogee_m']=f['summary'].get('apogee_m')
        for coord in ('east_m','north_m'):
            row[key+'_'+coord]=f[coord]
    for key,a,b in [('profile',standard,compatible),('std_damping',standard,sd),('compat_damping',cd,compatible)]:
        values=pair(a,b)
        for metric in ('height_pct','distance_m','limit_m','height_warning','position_warning'):
            row[key+'_'+metric]=None if values is None else values[metric]
    return row


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--workers',type=int,default=3)
    args=parser.parse_args()
    if args.output.exists():raise FileExistsError(args.output)
    queue=list(jobs())
    rows=[]
    with ProcessPoolExecutor(args.workers) as pool:
        for row in pool.map(one, queue, chunksize=1):
            rows.append(row)
            if len(rows)%12==0:
                print('Completed',len(rows),flush=True)
    write_table(args.output,rows)


if __name__=='__main__':
    main()

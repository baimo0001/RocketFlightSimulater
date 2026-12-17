"""Isolated software-only reruns on archived, matched inputs. No production dynamics changes."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import replace
from datetime import datetime, timezone
from functools import partial
import json
import math
from pathlib import Path
from unittest.mock import patch

import numpy as np

from rocket.crossflow import BodyLift
from rocket.dynamics import FlightDynamics
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from tools.rail_analysis import main_rows, read
from tools.rail_comparison import STATE
from tools.rail_manifest import sha, runtime
from tools.rail_study import differences, STUDY
from tools.review_features import table
from tools.rules_dataset import write_json, digest

MODES = ('predeploy', 'powered', 'preburnout')


def simulate(item, mode, cache):
    old, base, input_file, ref_hash = item
    key = old['id']
    if sha(input_file)!=old['input_sha256']:
        raise ValueError(('Unexpected input',key))
    p = json.loads(input_file.read_bytes())
    if not p['body']['crossflow_enabled'] or p['wind']['gust_enabled'] or p['wind']['speed_m_s']<=0:
        raise ValueError(('Wrong case',key))
    motor = build_motor(p)
    burnout = motor.burnout_time
    counts = dict(after_chute_rhs=0, coast_off_rhs=0, nonzero_post_chute_loads=0,
                  unequal_post_chute_rhs=0)

    class Gated(FlightDynamics):
        def __init__(self, project, motor, env, models, rail, deployments):
            super().__init__(project,motor,env,models,rail,deployments)
            if not isinstance(models.aerodynamics,BodyLift):
                raise ValueError('Expected existing crossflow wrapper')
            # Swap the entire aerodynamics object, including the force, moment
            # and tangent terms, while sharing the actual deployment registry.
            bare = replace(models,aerodynamics=models.aerodynamics.base)
            self.no_cross = FlightDynamics(project,motor,env,bare,rail,deployments)

        def evaluate(self,t,y,on_rail=False,details=False):
            opened = any(t>=when-1.e-10 for when in self.deployments.values())
            if opened:
                off = self.no_cross.evaluate(t,y,on_rail,details)
                if not details:
                    counts['after_chute_rhs'] += 1
                    if mode=='predeploy' and off!=super().evaluate(t,y,on_rail,False):
                        counts['unequal_post_chute_rhs'] += 1
                elif off['normal_force_n'] or off['pitch_moment_nm']:
                    counts['nonzero_post_chute_loads'] += 1
                return off
            if (mode=='powered' and motor.at(t)[0]<=0.) or (mode=='preburnout' and t>=burnout):
                if not details and t>=burnout:
                    counts['coast_off_rhs'] += 1
                return self.no_cross.evaluate(t,y,on_rail,details)
            return super().evaluate(t,y,on_rail,details)

    # Scoped to a single run inside a worker process.
    with patch('rocket.kernel.FlightDynamics',Gated):
        f = integrate_flight(p,motor,{'skip_risk':True})
    if f['status']!='landed' or not counts['after_chute_rhs']:
        raise ValueError(('Incomplete run',key,counts))
    ev={r['event']:r['time_s'] for r in f['events']}
    sample=np.array([[r[c] for c in STATE] for r in f['samples'] if
                     ev['rail_exit']-1.e-9<=r['time_s']<=ev['rail_exit']+3.03 or r['time_s'] in ev.values()])
    target=cache/key
    target.mkdir(exist_ok=True,parents=True)
    np.save(target/'states.npy',sample)
    write_json(target/'events.json',ev)
    h=f['summary']['apogee_m']
    ref={k:old['ref_'+k] for k in ('east_m','north_m','apogee_m')}
    diff=differences(h,f['east_m'],f['north_m'],ref,p['wind']['direction_deg'])
    pct=100*diff['along_error_m']/diff['reference_radius_m']
    return dict(id=key,variant=mode,configuration=old['configuration'],rail_m=old['rail_m'],
                wind_m_s=old['wind_m_s'],proxy_deg=old['proxy_deg'],
                baseline_pct=base['along_pct'],archived_cross_pct=old['along_pct'],
                rerun_pct=pct,change_pp=pct-old['along_pct'],abs_diff_pct=abs(pct),
                rerun_along_m=diff['along_error_m'],archived_along_m=old['along_error_m'],
                east_m=f['east_m'],north_m=f['north_m'],apogee_m=h,
                trajectory_delta_m=math.hypot(f['east_m']-old['east_m'],f['north_m']-old['north_m']),
                apogee_delta_m=h-old['apogee_m'],height_bias_pct=diff['height_bias_pct'],
                vector_error_m=diff['vector_error_m'],landing_10=diff['landing_10'],
                burnout_s=ev['burnout'],deployment_s=ev['deployment'],landing_s=ev['landing'],
                **counts,app_sha256=old['input_sha256'],reference_sha256=ref_hash,
                experiment_sha256=digest([old['input_sha256'],mode]),
                states_sha256=sha(target/'states.npy'),events_sha256=sha(target/'events.json'))


def rerun(mode, archive, cache, out, workers):
    with (archive/'manifest.csv').open() as stream:
        inputs={(r['id'],r['model']):r for r in csv.DictReader(stream)}
    cross={r['id']:r for r in read('cross')}
    jobs=[]
    for base in main_rows():
        if not base['wind_m_s']:continue
        key=base['id']
        rec=inputs[key,'or']
        if sha(archive/'inputs'/rec['input'])!=rec['input_sha256']:
            raise ValueError(('OR input fingerprint mismatch',key))
        for k in ('ref_east_m','ref_north_m','ref_apogee_m'):
            if base[k]!=cross[key][k]:raise ValueError(('Reference mismatch',key,k))
        jobs.append((cross[key],base,archive/'inputs'/inputs[key,'cross']['input'],rec['input_sha256']))
    if len(jobs)!=200: raise ValueError('Need all 200 nonzero wind comparisons')
    out.mkdir(parents=True,exist_ok=True)
    metadata=dict(variant=mode,start=datetime.now(timezone.utc).isoformat(),**runtime(),
                  script_sha256=sha(Path(__file__)),reference='cached',reference_environment=
                  json.loads((archive/'environment.json').read_text()),manifest_sha256=sha(archive/'manifest.csv'),
                  inputs_sha256=sha(STUDY/'cross.csv'))
    write_json(out/(mode+'.json'),metadata)
    rows=[]
    with ProcessPoolExecutor(workers) as pool:
        for result in pool.map(partial(simulate,mode=mode,cache=cache/mode),jobs):
            rows.append(result)
            if len(rows)%25==0:print(mode,len(rows),flush=True)
    table(out/(mode+'.csv'),rows)
    metadata.update(completed=datetime.now(timezone.utc).isoformat(),cases=len(rows),
                    results_sha256=sha(out/(mode+'.csv')))
    write_json(out/(mode+'.json'),metadata)
    print('position',max(x['trajectory_delta_m'] for x in rows),'angle<12',np.median(
        [x['rerun_pct'] for x in rows if x['proxy_deg']<12]),'pct>10',sum(x['abs_diff_pct']>10 for x in rows))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=MODES)
    for k in ('archive','cache','out'):parser.add_argument('--'+k,type=Path,required=True)
    parser.add_argument('--workers',type=int,default=5)
    rerun(**vars(parser.parse_args()))

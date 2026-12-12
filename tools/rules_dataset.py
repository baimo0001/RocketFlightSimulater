"""Freeze inputs and regenerate model-specific error-warning feature tables."""
import argparse
import copy
import csv
import hashlib
import json
import math
import multiprocessing
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT/'validation/rules_v2'
FEATURES = ('wind_m_s', 'rail_length_m', 'rail_exit_speed_m_s', 'rail_exit_alpha_deg',
            'max_alpha_all_deg', 'max_alpha_deg', 'rail_exit_wind_speed_ratio',
            'minimum_static_margin_cal', 'max_mach', 'max_dynamic_pressure_pa',
            'alpha_over_5_duration_s', 'lateral_impulse_proxy_pa_s')
PHYSICS_FILES = ('aerodynamics.py', 'crossflow.py', 'dynamics.py', 'kernel.py',
                 'diagnostic_features.py', 'motor.py', 'mass.py', 'attitude.py',
                 'wind.py', 'atmosphere.py', 'recovery.py', 'geometry.py')


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def verify_fingerprint(value):
    if value.get('sha256')!=digest({k:v for k,v in value.items() if k!='sha256'}):
        raise ValueError('Dataset or rule fingerprint mismatch')


def write_json(path, value):
    path=Path(path);path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def physics_fingerprint():
    return {name:hashlib.sha256((ROOT/'rocket'/name).read_bytes()).hexdigest() for name in PHYSICS_FILES}


def freeze_training(projects, output):
    source=ROOT/'docs/validation/configuration-matrix.json'
    raw=json.loads(source.read_text());rows=[]
    for row in raw['rows']:
        identifier=f"{row['case']}_wind_{row['wind_m_s']:g}_{row['mode']}"
        path=projects/identifier/'project.json'
        project=json.loads(path.read_text())
        rows.append(dict(id=identifier,configuration=row['case'],wind_m_s=row['wind_m_s'],
                         drag_mode=row['mode'],project=project,reference=row['openrocket'],
                         project_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                         matched_input_checks=row['matched_input_checks']))
    assert len(rows)==90 and len({r['configuration'] for r in rows})==15
    assert all(all(r['matched_input_checks'].values()) for r in rows)
    manifest=dict(schema=1,kind='training',reference='OpenRocket 23.09',jar_sha256=raw['jar_sha256'],
                  source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                  labels=dict(apogee='abs(app-ref) > 0.05*ref, ref > 0',
                              landing='abs(app-ref) > max(5 metres, 0.10*abs(ref))'),
                  rows=rows)
    manifest['sha256']=digest(manifest)
    if output.exists():
        if json.loads(output.read_text())!=manifest:raise ValueError('Refusing to replace a frozen input dataset')
    else:write_json(output,manifest)
    return manifest


def labels(apogee, distance, reference):
    height=reference['apogee_m'];radius=abs(reference['distance_m'])
    if height<=0:raise ValueError('Reference apogee must be positive for the apogee label')
    da=abs(apogee-height);dl=abs(distance-radius)
    return dict(apogee_absolute_error_m=da,apogee_relative_error=da/height,
                landing_absolute_error_m=dl,landing_relative_error=dl/radius if radius>1e-9 else None,
                landing_normalized_error=dl/max(radius,50.),
                apogee_label=da>.05*height,landing_label=dl>max(5.,.1*radius))


def verify_cases(data, manifest, count):
    """Check paired B cases by identity, including their reference-based labels."""
    verify_fingerprint(manifest)
    verify_fingerprint(data)
    if data['input_sha256'] != manifest['sha256']:
        raise ValueError('Wrong input manifest')
    source = {r['id']: r for r in manifest['rows']}
    if len(source) != count or len(manifest['rows']) != count:
        raise ValueError('Wrong number of unique reference cases')
    for model in ('legacy', 'crossflow'):
        rows = [r for r in data['rows'] if r['model'] == model and r['attitude'] == 'B']
        if len(rows) != count or {r['id'] for r in rows} != set(source):
            raise ValueError(f'{model}: missing, duplicated or unmatched B cases')
        for row in rows:
            entry = source[row['id']]
            if any(row[key] != entry[key] for key in ('configuration','wind_m_s','drag_mode')):
                raise ValueError(f"{row['id']}: case metadata mismatch")
            if row['rail_length_m'] != entry['project']['launch']['rail_length_m'] or not all(entry['matched_input_checks'].values()):
                raise ValueError(f"{row['id']}: input mismatch")
            expected = labels(row['apogee_m'], row['distance_m'], entry['reference'])
            if any(row[k] is not expected[k] for k in ('apogee_label','landing_label')):
                raise ValueError(f"{row['id']}: incorrect output label")


def simulate_case(task):
    entry,model,attitude,tight=task
    from rocket.project import validate_project, without_source_fields
    from rocket.motor import build_motor
    from rocket.kernel import integrate_flight
    p=copy.deepcopy(entry['project']);p['body']['crossflow_enabled']=model=='crossflow'
    p['attitude']['mode']=attitude
    if tight:
        p['solver'].update(method='DOP853',rtol=1e-10,atol=1e-12,max_step_s=.005)
        p['attitude']['max_step_s']=.005
    p=without_source_fields(p);validate_project(p);models=None
    if model=='finite_angle':
        from dataclasses import replace
        from rocket.models import build_models
        from tools.crossflow_experiment import CrossflowExperiment
        base=build_models(p)
        models=replace(base,aerodynamics=CrossflowExperiment(base.aerodynamics,p['body'],low_speed=True,finite_angle=True))
    f=integrate_flight(p,build_motor(p),models=models,retain_samples=False)
    if f['status']!='landed':raise ValueError(f"{entry['id']}/{model}/{attitude}: {f['status']}")
    summary=f['summary'];distance=math.hypot(f['east_m'],f['north_m'])
    result=dict(id=entry['id'],configuration=entry['configuration'],drag_mode=entry['drag_mode'],
                model=model,attitude=attitude,wind_m_s=entry['wind_m_s'],rail_length_m=p['launch']['rail_length_m'],
                **summary,distance_m=distance,east_m=f['east_m'],north_m=f['north_m'],
                **labels(summary['apogee_m'],distance,entry['reference']))
    return result


def generate(manifest, output, models=('legacy','crossflow'), attitudes=('A','B'), workers=6, tight=False):
    verify_fingerprint(manifest)
    # Run long flights early to avoid a single worker finishing the most expensive
    # configuration alone. Results are still sorted by model, attitude and case ID.
    entries=sorted(manifest['rows'],key=lambda e:e['reference']['flight_time_s'],reverse=True)
    tasks=[(entry,model,attitude,tight) for entry in entries for model in models for attitude in attitudes]
    rows=[]
    with ProcessPoolExecutor(max_workers=workers,mp_context=multiprocessing.get_context('spawn')) as pool:
        futures={pool.submit(simulate_case,task):task for task in tasks}
        for future in as_completed(futures):
            rows.append(future.result())
            if len(rows)%10==0 or len(rows)==len(tasks):
                print(f'completed {len(rows)}/{len(tasks)}',flush=True)
                write_json(output.with_suffix('.partial.json'),dict(rows=rows))
    rows.sort(key=lambda r:(r['model'],r['attitude'],r['id']))
    report=dict(schema=1,input_sha256=manifest['sha256'],physics=physics_fingerprint(),
                models=list(models),attitudes=list(attitudes),tight=tight,rows=rows)
    report['sha256']=digest(report)
    write_json(output,report)
    keys=['id','configuration','model','attitude','drag_mode',*FEATURES,
          'alpha_over_5_all_duration_s','lateral_impulse_proxy_all_pa_s',
          'apogee_m','distance_m','apogee_absolute_error_m','apogee_relative_error',
          'landing_absolute_error_m','landing_relative_error','landing_normalized_error','apogee_label','landing_label']
    with output.with_suffix('.csv').open('w',newline='',encoding='utf-8') as stream:
        writer=csv.DictWriter(stream,fieldnames=keys,extrasaction='ignore',lineterminator='\n')
        writer.writeheader();writer.writerows(rows)
    output.with_suffix('.partial.json').unlink(missing_ok=True)
    return report


def adoption_report(report):
    import numpy as np
    index={(r['id'],r['model'],r['attitude']):r for r in report['rows']}
    output={}
    for model in report['models']:
        if model=='legacy':continue
        output[model]={}
        for attitude in report['attitudes']:
            pairs=[(index[(r['id'],'legacy',attitude)],r) for r in report['rows'] if r['model']==model and r['attitude']==attitude]
            metrics={}
            for key in ('apogee_relative_error','landing_normalized_error'):
                before=np.array([a[key] for a,b in pairs]);after=np.array([b[key] for a,b in pairs]);delta=after-before
                metrics[key]=dict(median_before=float(np.median(before)),median_after=float(np.median(after)),
                    median_decreased=bool(np.median(after)<np.median(before)-1e-10),
                    largest_regression_percentage_points=float(100*delta.max()),
                    regressions_over_one_point=[dict(id=pairs[i][1]['id'],before=float(before[i]),after=float(after[i]))
                                               for i in np.flatnonzero(delta>.01+1e-10)])
            output[model][attitude]=dict(count=len(pairs),metrics=metrics,
                passed=all(m['median_decreased'] and not m['regressions_over_one_point'] for m in metrics.values()))
    return output


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    p=sub.add_parser('freeze');p.add_argument('--projects',type=Path,required=True)
    p.add_argument('--output',type=Path,default=DATA/'training_inputs.json')
    p=sub.add_parser('generate');p.add_argument('--inputs',type=Path,default=DATA/'training_inputs.json')
    p.add_argument('--output',type=Path,default=DATA.parent/'reproduced-pairs/paired.json');p.add_argument('--workers',type=int,default=6)
    p.add_argument('--models',nargs='+',default=['legacy','crossflow']);p.add_argument('--attitudes',nargs='+',default=['A','B'])
    p.add_argument('--tight',action='store_true')
    p=sub.add_parser('adoption');p.add_argument('--data',type=Path,default=DATA/'paired.json')
    p.add_argument('--output',type=Path,default=DATA.parent/'reproduced-pairs/adoption.json')
    args=parser.parse_args()
    if args.action=='freeze':
        result=freeze_training(args.projects,args.output);print(result['sha256'])
    elif args.action=='generate':
        manifest=json.loads(args.inputs.read_text())
        generate(manifest,args.output,args.models,args.attitudes,args.workers,args.tight)
    else:
        result=adoption_report(json.loads(args.data.read_text()));write_json(args.output,result)
        print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()

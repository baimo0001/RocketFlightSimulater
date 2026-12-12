"""Fit the documented 90-case diagnostic envelope and report its label errors."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import numpy as np
from rocket.launch_rules import legacy_profile as default_profile, evaluate_rules


def _diagnostic_case(task):
    from rocket.kernel import integrate_flight
    from rocket.motor import build_motor
    folder,row=task
    project=json.loads((folder/f"{row['case']}_wind_{row['wind_m_s']:g}_{row['mode']}"/'project.json').read_text())
    flight=integrate_flight(project,build_motor(project),retain_samples=False)
    return dict(case=row['case'],mode=row['mode'],wind_m_s=row['wind_m_s'],rail_length_m=project['launch']['rail_length_m'],
                **flight['summary'],error=max(row[k] for k in ('apogee_relative_difference','flight_time_relative_difference','landing_distance_relative_difference')),
                apogee_error=row['apogee_relative_difference'],time_error=row['flight_time_relative_difference'],distance_error=row['landing_distance_relative_difference'])


def collect_diagnostics(projects, source):
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    rows=json.loads(source.read_text())['rows']
    with ProcessPoolExecutor(max_workers=4,mp_context=multiprocessing.get_context('spawn')) as pool:
        return list(pool.map(_diagnostic_case,[(projects,row) for row in rows]))


def fit_envelope(rows):
    bad=np.array([r['error']>=.05 for r in rows]);mach=np.array([r['max_mach']>=.8 for r in rows])
    keys=('max_alpha_deg','rail_exit_wind_speed_ratio','rail_exit_speed_m_s')
    values=np.array([[r[k] if r[k] is not None else 1e9 for r in rows] for k in keys])
    cuts=[np.r_[-1.,(np.unique(v)[:-1]+np.unique(v)[1:])/2,1e10] for v in values]
    best=None
    for alpha in cuts[0]:
        for ratio in cuts[1]:
            base=(values[0]>alpha)|(values[1]>ratio)|mach
            predictions=base[None,:]|(values[2][None,:]<cuts[2][:,None])
            complete=np.all(predictions[:,bad],axis=1)
            scores=np.sum(predictions[:,~bad],axis=1)
            for index in np.flatnonzero(complete):
                score=(int(scores[index]),-float(alpha),float(cuts[2][index]))
                if best is None or score<best[0]:
                    best=(score,dict(alpha_deg=None if alpha==1e10 else float(alpha),
                                    wind_ratio=float(ratio),rail_speed_m_s=float(cuts[2][index])))
    profile=default_profile();predictions=[]
    for row in rows:
        checks=evaluate_rules(row,profile)
        predictions.append(any(r['category']=='validity' and r['severity']=='fail' for r in checks))
    predicted=np.array(predictions)
    tp=int(np.sum(predicted&bad));fp=int(np.sum(predicted&~bad));positives=int(np.sum(bad));negatives=int(np.sum(~bad))
    report=dict(sample_count=len(rows),error_definition='max(apogee, flight_time, landing_distance) relative difference; positive >= 0.05',
        high_difference=positives,low_difference=negatives,thresholds=best[1],
        true_positive=tp,false_negative=positives-tp,false_positive=fp,true_negative=negatives-fp,
        recall=tp/positives,false_positive_rate=fp/negatives,
        mandatory_mach_false_positive_floor=float(np.sum(mach&~bad)/negatives),
        acceptance=dict(recall_100_percent=tp==positives,false_positive_below_10_percent=fp/negatives<.1),
        low_difference_envelope={key:dict(minimum=min(r[key] for r in rows if r['error']<.05 and r[key] is not None),
                                         maximum=max(r[key] for r in rows if r['error']<.05 and r[key] is not None)) for key in keys},
        angle_identifiability='No independent maximum-angle cutoff improves the selected 100%-recall boundary; the runtime angle guard records the low-difference sample maximum.',
        evaluation_scope='Threshold fitting and label checks use these same 90 cases; held-out flight verification remains separate.')
    return report,predictions


def write_report(rows, source, output):
    output.mkdir(parents=True,exist_ok=True)
    report,predicted=fit_envelope(rows)
    report['reference_sha256']=hashlib.sha256(source.read_bytes()).hexdigest()
    report['rows']=rows
    (output/'validity-envelope.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    keys=('case','mode','wind_m_s','rail_length_m','rail_exit_speed_m_s','rail_exit_alpha_deg','max_alpha_deg','max_alpha_all_deg','max_mach','rail_exit_wind_speed_ratio','apogee_error','time_error','distance_error','error')
    with (output/'validity-envelope.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=[*keys,'flagged'],extrasaction='ignore');writer.writeheader()
        writer.writerows(dict(r,flagged=flag) for r,flag in zip(rows,predicted))
    print(json.dumps({k:v for k,v in report.items() if k!='rows'},ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    inputs=parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--diagnostics',type=Path,help='Current-kernel diagnostic rows JSON')
    inputs.add_argument('--projects',type=Path,help='Existing 90-case matrix working directory, recompute kernel diagnostics')
    parser.add_argument('--source',type=Path,default=Path('docs/validation/configuration-matrix.json'))
    parser.add_argument('--output',type=Path,default=Path('docs/validation'))
    args=parser.parse_args()
    rows=collect_diagnostics(args.projects,args.source) if args.projects else json.loads(args.diagnostics.read_text())
    if isinstance(rows,dict):rows=rows['rows']
    write_report(rows,args.source,args.output)

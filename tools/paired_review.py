"""Compare angular laws on historical cohorts. No prospective claims."""
from concurrent.futures import ProcessPoolExecutor,as_completed
import argparse
import csv
import json
import math
import numpy as np
from tools.rules_dataset import DATA,verify_fingerprint,labels,write_json
from rocket.motor import build_motor
from rocket.kernel import integrate_flight

OUTPUT=DATA.parent/'review'
VARIANTS=('base','both','force','moment','static_cp','fin_cap','nose_sine')


def run(entry,variant,mode,tight=False):
    p=entry['project']
    from rocket.project import without_source_fields
    p=without_source_fields(p)
    p['body']['crossflow_enabled']=variant!='base'
    p['attitude']['mode']=mode
    if tight:
        p['solver']=dict(p['solver'],rtol=1.e-10,atol=1.e-12,max_step_s=.005,method='DOP853')
        p['attitude']['max_step_s']=.005
    models=None
    if variant=='galejs_upper':
        # Galejs, What Barrowman Left Out (reprint, Apogee Newsletter
        # 470, p. 2), gives 1.1..1.5. Use the other published endpoint
        # with the same sine convention, solely for sensitivity analysis.
        from rocket.models import build_models
        from rocket.crossflow import BODY_LIFT_K
        models=build_models(p)
        models.aerodynamics.lift_scale*=1.5/BODY_LIFT_K
    f=integrate_flight(p,build_motor(p),dict(ablation=variant,skip_risk=True),
                       models=models,retain_samples=False)
    s=f['summary']
    row=dict(id=entry['id'],configuration=entry['configuration'],mode=mode,variant=variant,status=f['status'],
             height=s['apogee_m'],east=f['east_m'],north=f['north_m'],step_fraction=s['max_rotation_step_period_fraction'])
    if f['status']!='landed':
        raise RuntimeError(row)
    ref=entry['reference']
    metrics=labels(s['apogee_m'],math.hypot(f['east_m'],f['north_m']),ref)
    row.update(apogee=100*metrics['apogee_relative_error'],radial=100*metrics['landing_normalized_error'],
               vector=100*math.hypot(f['east_m']-ref['east_m'],f['north_m']-ref['north_m'])/max(ref['distance_m'],50.))
    return row


def assess(rows):
    result={}
    for tag in sorted({(r['cohort'],r['mode']) for r in rows}):
        part=[r for r in rows if (r['cohort'],r['mode'])==tag]
        variants=sorted({r['variant'] for r in part})
        stats={}
        for key in ('apogee','radial','vector'):
            values={v:np.array([r[key] for r in part if r['variant']==v]) for v in variants}
            stats[key]={}
            for v,errors in values.items():
                diff=errors-values['base']
                stats[key][v]=dict(n=len(errors),median=float(np.median(errors)),p95=float(np.percentile(errors,95)),
                                   worse=int((diff>1e-7).sum()),worse_by_over_1pp=int((diff>1.).sum()),
                                   worst_delta=float(diff.max()))
        result['_'.join(tag)]=stats
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--workers',type=int,default=5)
    choices=parser.add_mutually_exclusive_group()
    choices.add_argument('--tight',action='store_true')
    choices.add_argument('--coefficient',action='store_true')
    args=parser.parse_args()
    jobs=[]
    for name in (('convergence',) if args.tight else ('training','prospective')):
        manifest=json.loads((DATA/(name+'_inputs.json')).read_text())
        verify_fingerprint(manifest)
        for e in manifest['rows']:
            for mode in ('B','A'):
                variants=VARIANTS if mode=='B' and not args.tight else ('base','both')
                if args.coefficient:variants=('galejs_upper',)
                for variant in variants:
                    jobs.append((name,e,variant,mode))
    jobs.sort(key=lambda v:-v[1]['reference']['flight_time_s'])
    rows=[]
    with ProcessPoolExecutor(args.workers) as pool:
        pending={pool.submit(run,e,v,m,args.tight):name for name,e,v,m in jobs}
        for f in as_completed(pending):
            if f.exception():
                print('failed',repr(f.exception()),flush=True)
                for task in pending:task.cancel()
                raise f.exception()
            rows.append(dict(cohort=pending[f],**f.result()))
            if len(rows)%40==0:print(len(rows),len(jobs),flush=True)
    rows.sort(key=lambda r:(r['cohort'],r['mode'],r['id'],r['variant']))
    out=OUTPUT/('coefficient.csv' if args.coefficient else 'tight.csv' if args.tight else 'paired.csv')
    with out.open('w',newline='') as stream:
        w=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator='\n')
        w.writeheader()
        w.writerows(rows)
    if args.coefficient:
        with (OUTPUT/'paired.csv').open() as stream:
            baseline=[r for r in csv.DictReader(stream) if r['variant'] in ('base','both')]
        for row in baseline:
            for k in ('apogee','radial','vector'):row[k]=float(row[k])
        baseline.sort(key=lambda r:(r['cohort'],r['mode'],r['id'],r['variant']))
        key=lambda r:(r['cohort'],r['mode'],r['id'])
        if list(map(key,rows))!=[key(r) for r in baseline if r['variant']=='base']:
            raise ValueError('Unmatched coefficient comparison')
        write_json(OUTPUT/'coefficient_metrics.json',assess(baseline+rows))
    elif not args.tight:write_json(OUTPUT/'paired_metrics.json',assess(rows))


if __name__=='__main__':main()

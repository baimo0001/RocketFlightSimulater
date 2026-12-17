"""Read only the synthetic development cases. Estimate rates by configuration blocks."""
import argparse
from collections import Counter
import csv
import hashlib
from pathlib import Path

import numpy as np

from rocket.model_sensitivity import pair
from rocket.notice_rates import band, by_angle, flags, CHANNELS
from tools.rules_dataset import write_json
from tools.v2_validation import write_table

SEED=2026121704


def flight(row,key,status):
    return dict(status=status,summary={'apogee_m':float(row[key+'_apogee_m']) if row[key+'_apogee_m'] else None},
                **{c:float(row[key+'_'+c]) if row[key+'_'+c] else None for c in ('east_m','north_m')})


def pairs_from_row(row,mode):
    standard=flight(row,'standard',row['standard_status'])
    compatible=flight(row,'compatible','landed')
    damping=(standard,flight(row,'sd',row['alternate_standard_status'])) if mode=='standard' else (
                flight(row,'cd',row['alternate_compatible_status']),compatible)
    result={'profile':pair(standard,compatible),'damping':pair(*damping)}
    prefix='std_damping' if mode=='standard' else 'compat_damping'
    for key, archived in [('profile','profile'),('damping',prefix)]:
        value=result[key]
        for metric in ('height_warning','position_warning'):
            if row[archived+'_'+metric]!=('' if value is None else str(value[metric])):
                raise ValueError('Changed thresholds or mismatched flags for '+row['id'])
    return result


def summarize(source,primary_angle=False):
    with source.open(encoding='utf-8-sig',newline='') as stream:
        rows=list(csv.DictReader(stream))
    names=sorted(set(r['configuration'] for r in rows))
    ids={k:i for i,k in enumerate(names)}
    if (len(rows)!=720 or len({r['id'] for r in rows})!=720 or len(names)!=120 or
        set(Counter(r['configuration'] for r in rows).values())!={6}):
        raise ValueError('Expected 120 configurations with 6 trials each')
    rng=np.random.default_rng(SEED)
    weights=np.zeros((10000,len(names)),dtype=float)
    for cohort in ('development','extension'):
        ix=[i for i,x in enumerate(names) if x.startswith(cohort+'_')]
        if len(ix)!=60:raise ValueError('Incorrect cohort')
        weights[:,ix]=rng.multinomial(60,[1/60]*60,len(weights))
    table=[]
    groups=[]
    for mode in ('standard','openrocket23'):
        angle_key='compat_angle_deg' if primary_angle and mode=='openrocket23' else 'rail_exit_alpha_deg'
        cases=[(float(r[angle_key]) if r[angle_key] else None,
                pairs_from_row(r,mode)) for r in rows]
        layers=by_angle(cases)
        for item in layers:
            label=item['band']
            selected=[(ids[r['configuration']],flags(p)) for r,(angle,p) in zip(rows,cases,strict=True)
                      if label=='全部' or band(angle)==label]
            for channel in CHANNELS:
                n=np.zeros(len(names));k=n.copy()
                for index,record in selected:
                    if record[channel] is not None:
                        n[index]+=1
                        k[index]+=record[channel]
                numerator=weights@k
                denominator=weights@n
                y=numerator[denominator>0]/denominator[denominator>0]
                # Degenerate 0/0 or 1/1 empirical resamples are not uncertainty bounds.
                ci=(np.percentile(y,[2.5,97.5]).tolist()
                    if 0<k.sum()<n.sum() and np.count_nonzero(n)>1 else [None,None])
                observed=item[channel]
                if (int(k.sum()),int(n.sum()))!=(observed['hits'],observed['assessed']):
                    raise ValueError('Count mismatch')
                details=dict(groups=int(np.count_nonzero(n)),ci95_lower=ci[0],ci95_upper=ci[1])
                observed.update(details)
                table.append(dict(mode=mode,band=label,channel=channel,n=item['n'],**observed))
        groups.append(dict(mode=mode,rates=layers))
    design='development and extension only, '+('active B exit angle' if primary_angle else 'common standard B exit angle')
    return dict(seed=SEED,design=design,
                groups=len(names),n=len(rows),rows_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                interval='10,000 two-stratum paired configuration bootstrap resamples; omit degenerate intervals',
                by_mode=groups),table


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--primary-angle',action='store_true',
                        help='Stratify by the active profile as in the product, instead of a common standard B angle')
    args=parser.parse_args()
    report,table=summarize(args.source,args.primary_angle)
    write_json(args.output,report)
    write_table(args.output.with_suffix('.csv'),table)

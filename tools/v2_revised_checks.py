"""Retrospective diagnostics. Preserve all original observations and gate decisions."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from scipy.stats import binom

from tools.error_warning_fit import wilson
from tools.rules_dataset import write_json
from tools.v2_audit import ARCHIVE, check, read
from tools.v2_coverage_repeat import aggregate, SIGMAS, TRIALS
from tools.v2_parity import compare, read as load_table


def intersects(interval):
    low, high = interval
    check(0 <= low <= high <= 1, 'Invalid interval')
    return high >= .94 and low <= .96


def coverage(hits, n):
    check(0 <= hits <= n and n > 0, 'Invalid count')
    interval = wilson(hits,n)
    return dict(hits=hits, n=n, estimate=hits/n, wilson95=interval, intersects=intersects(interval))


def pooled(repeats):
    original = read(ARCHIVE, 'statistics')
    merged = aggregate(repeats['batches'])
    check(merged == repeats['pooled'], 'Repeat summary mismatch')
    results = []
    for j, sigma in enumerate(SIGMAS):
        a = original['parabolic_control'][j]
        b = merged[j]
        check(a['sigma_m']==b['sigma_m']==sigma and a['trials']==TRIALS, 'Control mismatch')
        for batch in repeats['batches']:
            r = batch['rows'][j]
            check(r['sigma_m']==sigma and r['trials']==TRIALS and
                  r['hits']/r['trials']==r['coverage'] and 0<=r['hits']<=TRIALS, 'Batch mismatch')
        results.append(dict(sigma_m=sigma, initial=a['coverage'], original_pass=a['accepted'],
                            additional=coverage(b['hits'], b['n']),
                            all_21=coverage(a['hits']+b['hits'],a['trials']+b['n'])))
    return dict(post_hoc=True, control='parabolic', primary='additional', rows=results,
                batch_outside_if_true_95=float(binom.cdf(464,500,.95)+binom.sf(485,500,.95)),
                nominal_lower_7_of_7=.05**(1/7))


def common(rows):
    return [{k:v for k,v in r.items() if k!='result_sha256'} for r in rows]


def revised(reference, trial):
    # Original checks include nonfinite rejection. Keep the original verdict
    # next to the revised one. The horizontal tolerance uses the vector norm.
    old = compare(reference, trial)
    maxima = {'horizontal_m':0.,'apogee_m':0.,'time_s':0.}
    bad = []
    fixed = {'index','project_hash','body_hash','physics','status','order'}
    for i,(a,b) in enumerate(zip(reference,trial,strict=True)):
        if any(a[k]!=b[k] for k in fixed):
            bad.append([i,'input_or_status_or_event_order'])
            continue
        if any(not a[k] or not b[k] for k in ('time_s','apogee_m')):
            raise ValueError('Missing time or height')
        deltas = {k:abs(float(a[k])-float(b[k])) for k in ('apogee_m','time_s')}
        for row in (a,b):
            if row['status'] not in ('landed','truncated') or any(
                    bool(row[k])!=(row['status']=='landed') for k in ('east_m','north_m')):
                raise ValueError('Missing or unexpected endpoint')
        if a['status']=='landed':
            deltas['horizontal_m'] = math.hypot(*(float(a[k])-float(b[k]) for k in ('east_m','north_m')))
        for key, delta in deltas.items():
            maxima[key]=max(maxima[key],delta)
            if delta>.001:
                bad.append([i,key])
    return dict(post_hoc=True,n=old['n'],original_rows_outside=len({x[0] for x in old['violations']}),
                exact_rows=old['exact_rows'],revised_pass=not bad,maximum=maxima,violations=bad)


def report(first, second, reference):
    a,b = load_table(first),load_table(second)
    check(len(a)==len(b)==1000 and all(len(v['result_sha256'])==64 for v in a+b), 'Missing full outputs')
    data = revised(common(load_table(reference)),common(a))
    data['same_build_exact'] = first.read_bytes()==second.read_bytes()
    data['same_build_rows'] = sum(x==y for x,y in zip(a,b,strict=True))
    for key,path in [('first',first),('second',second),('reference',reference)]:
        data[key+'_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
    return data


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('first',type=Path)
    parser.add_argument('second',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--reference',type=Path,default=ARCHIVE/'arm64_1000.csv')
    args=parser.parse_args()
    data=report(args.first,args.second,args.reference)
    write_json(args.output, data)
    print(json.dumps(data,indent=2))
    if not data['revised_pass'] or not data['same_build_exact']:
        raise SystemExit(1)

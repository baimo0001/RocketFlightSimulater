"""Freeze the comparison protocol before generating external prospective results.

The output directory is append-only. Incomplete runs require the same rules,
source hashes and design. Published evaluations cannot be rescored in place.
"""
import argparse
import csv
import gzip
import json
from pathlib import Path

import numpy as np

from rocket.risk import BASE,DIRECTION,evaluate
from tools.error_warning_fit import confusion,roc
from tools.fit_review import LABELS,grouped,train,matrix,metrics
from tools.rail_manifest import sha
from tools.rules_dataset import ROOT,canonical,digest,verify_fingerprint,write_json
from tools.v2_validation import write_table,calculate
from tools.v2_grid import design,reference

NUMERIC=('vector_pct','height_pct','along_pct','rail_m','wind_m_s')
SOURCES=('rocket/models.py','rocket/aerodynamics.py','rocket/atmosphere.py',
         'rocket/geometry.py','rocket/kernel.py','rocket/mass.py','rocket/attitude.py',
         'rocket/motor.py','rocket/project.py','rocket/dynamics.py','rocket/accelerator.py','rocket/_point.pyx',
         'rocket/dense.py','rocket/compatibility.py','rocket/crossflow.py','rocket/recovery.py','rocket/environment.py','rocket/recovery23.py',
         'rocket/wind.py','rocket/risk.py','rocket/diagnostic_features.py',
         'tools/v2_validation.py','tools/v2_grid.py','tools/validation_design.py',
         'tools/OpenRocketReference.java','tools/validate_configuration_matrix.py','tools/v2_freeze.py')


def fingerprints():
    return {name:sha(ROOT/name) for name in SOURCES}


def development(folder):
    rows=[]
    for name in ('development','extension'):
        with (folder/(name+'.csv')).open(encoding='utf-8-sig') as f:
            rows.extend(csv.DictReader(f))
    assert len(rows)==720 and len({r['configuration'] for r in rows})==120
    for r in rows:
        for k in BASE+NUMERIC:r[k]=float(r[k])
        for k in LABELS:
            if r[k] not in ('False','True'):raise ValueError(k)
            r[k]=r[k]=='True'
    return rows


def fit(rows):
    x=matrix(rows,BASE)
    groups=np.array([r['configuration'] for r in rows])
    rules=dict(version=4,physics='openrocket23',development_sha256=digest(rows),
               method='monotone logistic, Platt calibration with grouped folds, leave-one-configuration-out',
               bounds={k:[min(r[k] for r in rows),max(r[k] for r in rows)] for k in BASE},
               models={},unavailable={},counts={},hard_exclusion=False)
    audit={}
    for label in LABELS:
        y=np.array([r[label] for r in rows])
        rules['counts'][label]=dict(positives=int(y.sum()),groups=len(set(groups[y])))
        item=audit[label]=dict(single_auc={k:roc(y,x[:,j])['auc'] for j,k in enumerate(BASE)})
        if not y.any() or y.all():
            rules['unavailable'][label]='single_class'
            continue
        oof=grouped(x,y,groups)
        for name in ('warning','exceeded','recall95'):
            item[name]=metrics(rows,y,oof[name])
        item['roc']=roc(y,oof['score'])
        m=train(x,y,groups)
        for key in ('weights','means','scales'):
            m[key]=dict(zip(BASE,map(float,m[key])))
        rules['models'][label]=m
    rules['sha256']=digest(rules)
    return rules,audit


def freeze(folder,out):
    if (out/'protocol.json').exists():raise FileExistsError('Protocol already frozen')
    rows=development(folder)
    rules,audit=fit(rows)
    out.mkdir(exist_ok=True,parents=True)
    write_json(out/'rules_v4.json',rules)
    write_json(out/'grouped.json',audit)
    write_table(out/'development.csv',rows)
    cases=design('prospective')
    # No overlap with either training seed sequence, even between different
    # pairing schemes. Each geometry has exactly two matched weather inputs.
    assert not ({str(c['seed']) for c in cases}&{r['seed'] for r in rows})
    assert len({c['seed'] for c in cases})==60 and len(cases)==120
    old_ids=set()
    from tools.validation_design import design as prior
    from tools.v2_grid import design as new
    def shape(e):
        return digest({k:v for k,v in e['project']['body'].items() if k!='drag_model'})
    for trainset in (prior('development'),prior('holdout'),new('extension')):
        old_ids.update(map(shape,trainset))
        assert not ({c['seed'] for c in cases}&{r['seed'] for r in trainset})
    assert not old_ids.intersection(map(shape,cases))
    protocol=dict(version=1,model='openrocket23',design_sha256=digest(cases),
                  rule_sha256=rules['sha256'],files=fingerprints(),configurations=60,
                  trials=120,thresholds=dict(vector_p95_pct=2.,vector_max_pct=5.,
                      apogee_p95_pct=.5,abs_median_along_pct=.2,abs_duration_max_exclusive_s=.05),
                  denominator='2D reference radius, no floor; landing_10 uses max(5 m, 10%)',
                  weighting='equal geometry weight, two drag modes per configuration',
                  quantile='linear',drop_failures=False)
    protocol['sha256']=digest(protocol)
    write_json(out/'protocol.json',protocol)
    print(rules['sha256'],rules['counts'],flush=True)


def describe(rows):
    v,h,d,a=(np.array([r[k] for r in rows]) for k in ('vector_pct','height_pct','descent_abs_s','along_pct'))
    return dict(n=len(rows),configurations=len({r['configuration'] for r in rows}),
                vector_mean_pct=float(v.mean()),vector_p95_pct=float(np.percentile(v,95)),
                vector_max_pct=float(v.max()),apogee_p95_pct=float(np.percentile(h,95)),
                apogee_max_pct=float(h.max()),median_along_pct=float(np.median(a)),
                abs_duration_max_s=float(d.max()),duration_pass=int((d<.05).sum()))


def assess(folder,out,jar,classes):
    lock=out/'protocol.json'
    protocol=json.loads(lock.read_text())
    rules=json.loads((out/'rules_v4.json').read_text())
    verify_fingerprint(protocol)
    verify_fingerprint(rules)
    cases=design('prospective')
    assert protocol['files']==fingerprints() and rules['sha256']==protocol['rule_sha256']
    assert protocol['design_sha256']==digest(cases)
    done=out/'prospective.json'
    if done.exists():raise FileExistsError('Already assessed')
    folder=folder/protocol['sha256']
    folder.mkdir(exist_ok=True,parents=True)
    record=folder/'reference.json'
    if not record.exists():
        reference(cases,folder/'or',jar,classes)
        write_json(record,cases)
    entries=json.loads(record.read_text())
    if [{k:r[k] for k in c} for r,c in zip(entries,cases,strict=True)]!=cases:
        raise ValueError('Input changed')
    rows=calculate(entries,folder/'app',4)
    for r,e in zip(rows,entries,strict=True):
        if digest(e['project'])!=r['input_sha256']:raise ValueError('Project hash mismatch')
        events=e['events']
        duration=events['GROUND_HIT']-events['RECOVERY_DEVICE_DEPLOYMENT']
        risk=evaluate(r,rules)
        r.update(ref_duration_s=duration,descent_abs_s=abs(r['t_land']-r['t_dep']-duration),
                 tumble='TUMBLE' in events or 'TUMBLING' in events,
                 state=risk['state'],outside=' '.join(risk.get('outside',[])))
        for label in LABELS:
            prediction=risk['outputs'].get(label)
            r[label+'_p']=prediction['probability'] if prediction else None
            r[label+'_warning']=prediction['warning'] if prediction else None
    result=dict(protocol_sha256=protocol['sha256'],rows_sha256=digest(rows),
                all=describe(rows),subsets={},warnings={})
    for key in ('transition','drag_mode','nose','fins','rail_m','tumble'):
        for value in {r[key] for r in rows}:
            result['subsets'][key+'='+str(value)]=describe([r for r in rows if r[key]==value])
    for label in LABELS:
        subset=[r for r in rows if r[label+'_warning'] is not None]
        result['warnings'][label]=dict(positives=sum(r[label] for r in rows),
            assessed=len(subset),assessment=metrics(subset,[r[label] for r in subset],
                [r[label+'_warning'] for r in subset]) if subset else None)
    v=result['all']
    limits=protocol['thresholds']
    result['checks']={k:v[k]<=limits[k] for k in ('vector_p95_pct','vector_max_pct','apogee_p95_pct')}
    result['checks'].update(duration=v['abs_duration_max_s']<limits['abs_duration_max_exclusive_s'],
                            along=abs(v['median_along_pct'])<=limits['abs_median_along_pct'])
    result['sha256']=digest(result)
    write_table(out/'prospective.csv',rows)
    (out/'reference.json.gz').write_bytes(gzip.compress(canonical(entries),mtime=0))
    write_json(done,result)
    print(result['all'],result['checks'])


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['freeze','assess'])
    p.add_argument('folder',type=Path)
    p.add_argument('--out',type=Path,default=ROOT/'validation/v2_release')
    p.add_argument('--jar',type=Path)
    p.add_argument('--classes',type=Path)
    a=p.parse_args()
    if a.action=='freeze':freeze(a.folder,a.out)
    else:assess(a.folder,a.out,a.jar,a.classes)

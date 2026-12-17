"""Nested grouped evaluation, monotonic logistic scores and independent freeze."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit
from rocket.risk import BASE,DISAGREEMENT,DIRECTION,probability,evaluate
from tools.error_warning_fit import confusion,roc
from tools.evaluate_rules_v2 import clustered_intervals
from tools.rules_dataset import write_json,digest,verify_fingerprint
from tools.validation_design import DEST
from tools.review_features import table

LABELS=('apogee_5','landing_10')
KEYS=BASE+DISAGREEMENT


def read(path):
    with path.open(encoding='utf8') as f:
        rows=list(csv.DictReader(f))
    for r in rows:
        for k in KEYS:r[k]=float(r[k])
        for k in ('apogee','landing'):
            for level in (5,10,20):
                key=f'{k}_{level}'
                if r[key] not in ('True','False'):raise ValueError(key)
                r[key]=r[key]=='True'
    if len({r['id'] for r in rows})!=len(rows):raise ValueError('Repeated ID')
    return rows


def fit(x,y,calibration=False):
    # Nonnegative coefficients in signed predictor coordinates.
    mu=x.mean(axis=0)
    sd=x.std(axis=0)
    sd=np.where(sd<1.e-10,1.,sd)
    z=np.column_stack((np.ones(len(y)),(x-mu)/sd))
    reg=np.r_[.001,np.full(x.shape[1],.1 if calibration else 1.)]
    def loss(b):
        score=z@b
        return np.logaddexp(0.,score).sum()-y@score+.5*b@(reg*b),z.T@(expit(score)-y)+reg*b
    opt=minimize(loss,np.zeros(z.shape[1]),jac=True,bounds=[(None,None)]+[(0.,None)]*x.shape[1],
                 method='L-BFGS-B',options={'ftol':1.e-11,'maxiter':300})
    if not opt.success:raise ValueError(opt.message)
    return dict(intercept=opt.x[0],weights=opt.x[1:],means=mu,scales=sd)


def score(m,x):
    return m['intercept']+((x-m['means'])/m['scales'])@m['weights']


def decide(labels,scores,target=.98):
    y=np.asarray(labels,bool)
    if not y.any() or y.all():return None,None
    order=np.argsort(-np.asarray(scores),kind='stable')
    ranked=np.asarray(scores)[order]
    ends=np.r_[np.where(np.diff(ranked)!=0)[0],len(y)-1]
    hits=np.cumsum(y[order])[ends]
    # Largest threshold meeting recall minimizes false alarms. Keep ties.
    alert=ranked[ends[np.flatnonzero(hits>=target*y.sum())[0]]]
    eligible=ends[(hits/(ends+1)>=.90)&(ranked[ends]>=alert)]
    hard=ranked[eligible[-1]] if len(eligible) else None
    return float(alert),None if hard is None else float(hard)


def train(x,y,g):
    groups=np.unique(g)
    # Fixed inner folds. No row of an outer configuration contributes.
    fold=np.searchsorted(groups,g)%min(5,len(groups))
    held=np.empty(len(y))
    for k in np.unique(fold):
        test=fold==k
        held[test]=score(fit(x[~test],y[~test]),x[test])
    cal=fit(held[:,None],y,True)
    slope=float(cal['weights'][0]/cal['scales'][0])
    offset=float(cal['intercept']-slope*cal['means'][0])
    p=expit(slope*held+offset)
    notice,exceeded=decide(y,p)
    return dict(**fit(x,y),slope=slope,offset=offset,notice=notice,exceeded=exceeded,
                recall95_cut=decide(y,p,.95)[0])


def grouped(x,y,g):
    values={k:np.zeros(len(y),dtype=float if k=='score' else bool) for k in ('score','warning','exceeded','recall95')}
    for key in np.unique(g):
        test=g==key
        m=train(x[~test],y[~test],g[~test])
        p=expit(m['slope']*score(m,x[test])+m['offset'])
        values['score'][test]=p
        for decision,field in [('warning','notice'),('exceeded','exceeded'),('recall95','recall95_cut')]:
            if m[field] is not None:values[decision][test]=p>=m[field]
    return values


def matrix(rows,keys):
    return np.array([[DIRECTION[k]*np.log1p(max(0.,r[k])) if not k.endswith('_cal') else -r[k]
                     for k in keys] for r in rows])


def metrics(rows,y,predictions):
    c=confusion(y,predictions)
    source=[dict(configuration=r['configuration'],label=bool(a),prediction=bool(b))
            for r,a,b in zip(rows,y,predictions,strict=True)]
    c['clustered']=clustered_intervals(source)
    return c


def summarize(rows,results,outdir):
    details={}
    curves=[]
    for label,predictions in results.items():
        y=np.array([r[label] for r in rows])
        details[label]={k:metrics(rows,y,predictions[k]) for k in ('warning','exceeded','recall95')}
        details[label]['brier']=float(np.mean((y-predictions['score'])**2))
        details[label]['roc']={}
        for level in (5,10,20):
            target=label.split('_')[0]+'_'+str(level)
            curve=roc([r[target] for r in rows],predictions['score'])
            details[label]['roc'][target]={k:v for k,v in curve.items() if k!='points'}
            curves.extend(dict(target=target,**p) for p in curve['points'])
    if curves:table(outdir,curves)
    return details


def build(rows,save=False):
    if len(rows)!=360 or len({r['configuration'] for r in rows})!=60:raise ValueError('Incomplete design')
    groups=np.array([r['configuration'] for r in rows])
    x=matrix(rows,KEYS)
    models={}
    preds={}
    auc=[]
    for label in LABELS:
        y=np.array([r[label] for r in rows])
        for j,k in enumerate(KEYS):
            a=roc(y,x[:,j])
            auc.append(dict(label=label,feature=k,direction=DIRECTION[k],auc=a['auc'],positives=a['positives']))
        preds[label]=grouped(x,y,groups)
        m=train(x,y,groups)
        for key in ('weights','means','scales'):m[key]=dict(zip(KEYS,map(float,m[key])))
        models[label]=m
    frozen=dict(version=3,development_sha256=digest(rows),models=models,
                bounds={k:[min(r[k] for r in rows),max(r[k] for r in rows)] for k in KEYS},
                method='monotone logistic, grouped Platt calibration, nested leave-one-configuration-out')
    frozen['sha256']=digest(frozen)
    if save:
        if (DEST/'frozen.json').exists():raise FileExistsError('Refusing to overwrite a freeze')
        table(DEST/'feature_auc.csv',auc)
        dev=summarize(rows,preds,DEST/'roc_development.csv')
        write_json(DEST/'grouped_metrics.json',dev)
        table(DEST/'oof.csv',[dict(id=r['id'],configuration=r['configuration'],
              **{key+'_'+field:column[i] for key,d in preds.items() for field,column in d.items()})
              for i,r in enumerate(rows)])
        write_json(DEST/'frozen.json',frozen)
    return frozen,preds


def prospective(rows):
    path=DEST/'prospective_metrics.json'
    if path.exists():raise FileExistsError('Independent assessment already recorded')
    rules=json.loads((DEST/'frozen.json').read_text())
    development=read(DEST/'development.csv')
    verify_fingerprint(rules)
    ref=json.loads((DEST/'holdout_reference.json').read_text())
    verify_fingerprint(ref)
    if (rules['development_sha256']!=digest(development) or ref['rules_sha256']!=rules['sha256']
            or len(rows)!=60 or len(ref['rows'])!=len(rows)):raise ValueError('Mismatched freeze')
    for k in ('configuration','seed','geometry'):
        keys={r[k] for r in rows}
        if len(keys)!=len(rows) or keys&{r[k] for r in development}:raise ValueError('Overlap '+k)
    if [r['input_sha256'] for r in rows]!=[r['input_sha256'] for r in ref['rows']]:raise ValueError('Unmatched holdout')
    audit=[evaluate(r,rules) for r in rows]
    valid=np.array([a['state']!='unassessed' for a in audit])
    out={}
    for label,m in rules['models'].items():
        scores=np.array([probability(r,m) for r in rows])
        eligible=lambda k: (scores>=m[k]) if m[k] is not None else np.zeros(len(rows),bool)
        out[label]=dict(score=scores,warning=eligible('notice'),exceeded=eligible('exceeded'),recall95=eligible('recall95_cut'))
    result=dict(sha256_rules=rules['sha256'],data_sha256=digest(rows),total=len(rows),
                assessed=int(valid.sum()),raw=summarize(rows,out,DEST/'roc_holdout.csv'))
    for mode,keep in [('assessed_only',valid),('operational',np.ones(len(rows),bool))]:
        sample=[r for r,k in zip(rows,keep) if k]
        result[mode]={}
        for label,pred in out.items():
            y=np.array([r[label] for r in sample])
            result[mode][label]={key:metrics(sample,y,(column & valid)[keep])
                                 for key,column in pred.items() if key!='score'}
    result['sha256']=digest(result)
    write_json(path,result)
    table(DEST/'prospective_predictions.csv',[dict(id=r['id'],state=a['state'],outside=','.join(a.get('outside',[])),
          **{key+'_'+field:col[i] for key,d in out.items() for field,col in d.items()}) for i,(a,r) in enumerate(zip(audit,rows))])


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=('freeze','assess'))
    args=parser.parse_args()
    if args.action=='freeze':build(read(DEST/'development.csv'),True)
    else:prospective(read(DEST/'holdout.csv'))

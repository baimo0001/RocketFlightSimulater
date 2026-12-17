"""Paired AUC and crossflow sensitivity. Read-only access to the v3 prediction archive."""
import json
import math
from itertools import product

import numpy as np
from tools.rail_analysis import main_rows,read,fit_power
from tools.rail_study import STUDY,DEST,indexed,RAILS
from tools.fit_review import read as frozen_rows
from tools.rules_dataset import verify_fingerprint,digest
from tools.review_features import table


def auc_comparison(y, scores, resamples=20000):
    """Bootstrap independent configurations within outcome strata, jointly across predictors."""
    n1=int(y.sum())
    n0=len(y)-n1
    rng=np.random.default_rng(np.random.SeedSequence([20261214,0,92]))
    pos=rng.multinomial(n1,np.ones(n1)/n1,size=resamples)/n1
    neg=rng.multinomial(n0,np.ones(n0)/n0,size=resamples)/n0
    boot={}
    result={'n':len(y),'positive':n1,'negative':n0}
    def ci(v):return np.percentile(v,[2.5,97.5]).tolist()
    for key,s in scores.items():
        delta=s[y,None]-s[None,~y]
        concordance=(delta>0)+.5*(delta==0)
        boot[key]=((pos@concordance)*neg).sum(1)
        result[key]=dict(auc=float(concordance.mean()),ci95=ci(boot[key]))
        # Retrospective ROC operating points only. No classifier threshold is saved.
        for target in (.95,.98):
            cut=sorted(s[y],reverse=True)[math.ceil(n1*target)-1]
            alarm=s>=cut
            result[key]['roc'+str(round(100*target))]=dict(tp=int(sum(alarm&y)),fp=int(sum(alarm&~y)))
    result['v3_minus_angle']=dict(delta=result['v3']['auc']-result['angle']['auc'],
                                  ci95=ci(boot['v3']-boot['angle']))
    return result


def holdout(root):
    rows=frozen_rows(DEST/'holdout.csv')
    historical=json.loads((DEST/'prospective_metrics.json').read_text())
    verify_fingerprint(historical)
    frozen=json.loads((DEST/'frozen.json').read_text())
    verify_fingerprint(frozen)
    if historical['data_sha256']!=digest(rows) or historical['sha256_rules']!=frozen['sha256']:
        raise ValueError('Frozen evaluation changed')
    pred=indexed(DEST/'prospective_predictions.csv')
    if len({r['configuration'] for r in rows})!=60 or set(pred)!={r['id'] for r in rows}:
        raise ValueError('Unexpected holdout')
    from rocket.risk import probability
    records=[]
    for r in rows:
        p=pred[r['id']]
        score=float(p['landing_10_score'])
        if abs(score-probability(r,frozen['models']['landing_10']))>1.e-10:
            raise ValueError('Changed v3 prediction')
        records.append(dict(id=r['id'],configuration=r['configuration'],label=r['landing_10'],
                            wind_m_s=float(r['wind_m_s']),exit_speed_m_s=r['rail_exit_speed_m_s'],
                            angle=math.degrees(math.atan2(float(r['wind_m_s']),r['rail_exit_speed_m_s'])),
                            v3=score,state=p['state'],outside=p['outside']))
    table(root/'holdout_auc.csv',records)
    results={}
    for name,sub in [('all',records),('assessed',[r for r in records if r['state']!='unassessed'])]:
        y=np.array([r['label'] for r in sub])
        scores={key:np.array([r[key] for r in sub]) for key in ('angle','v3')}
        results[name]=auc_comparison(y,scores)
    return results


def crossing(fit):
    """Angle where the fixed part predicts −10%. Extrapolated roots need flags."""
    return 30*((-10.-fit['intercept'])/fit['slope'])**(1./fit['power'])


def powers(rows, iterations=3000):
    x,y=[np.array([r[k] for r in rows]).reshape(10,20) for k in ('proxy_deg','along_pct')]
    fit=fit_power(x,y)
    rng=np.random.default_rng(np.random.SeedSequence([20261214,0,91]))
    draws=[fit_power(x[i],y[i]) for i in rng.integers(0,len(x),(iterations,len(x)))]
    limits=np.array([crossing(f) for f in draws])
    fit.update(ci95=np.percentile([r['power'] for r in draws],[2.5,97.5]).tolist(),
               negative10_deg=crossing(fit),negative10_ci95=np.percentile(limits,[2.5,97.5]).tolist(),
               outside_share=float((limits>x.max()).mean()),max_angle_deg=float(x.max()),
               above_10=int((abs(y)>10.).sum()))
    return fit


def variants(root):
    base=main_rows(root)
    alt={r['id']:r for r in read('cross',root)}
    assert len(alt)==len(base) and all(alt[r['id']]['ref_east_m']==r['ref_east_m'] for r in base)
    zero=[r for r in base if not r['wind_m_s']]
    windy=[r for r in base if r['wind_m_s']>0]
    output=[]
    for label,block in [('all',windy),('below10',[r for r in windy if r['proxy_deg']<10.])]+[
            (str(rail),[r for r in windy if r['rail_m']==rail]) for rail in RAILS]:
        a=np.array([abs(r['along_pct']) for r in block])
        b=np.array([abs(alt[r['id']]['along_pct']) for r in block])
        output.append(dict(group=label,n=len(a),base_median=np.median(a),cross_median=np.median(b),
                           base_mean=a.mean(),cross_mean=b.mean(),base_p95=np.percentile(a,95),
                           cross_p95=np.percentile(b,95),improved=int(sum(b<a)),worse_1pp=int(sum(b-a>1.)),
                           worst_regression_pp=float(max(b-a))))
    table(root/'crossflow_summary.csv',output)
    reversals=[]
    for cfg,wind in product(sorted({r['configuration'] for r in windy}),(2,4,6,8)):
        block=sorted([r for r in windy if r['configuration']==cfg and r['wind_m_s']==wind],key=lambda r:r['rail_m'])
        for u,v in zip(block,block[1:]):
            if u['along_pct']>v['along_pct']:
                reversals.append(dict(configuration=cfg,wind_m_s=wind,start_rail_m=u['rail_m'],end_rail_m=v['rail_m'],
                                      start_deg=u['proxy_deg'],end_deg=v['proxy_deg'],start_pct=u['along_pct'],
                                      end_pct=v['along_pct'],reversal_pp=u['along_pct']-v['along_pct']))
    table(root/'reversals.csv',reversals)
    return dict(baseline=powers(windy),cross=powers([alt[r['id']] for r in windy]),
                zero_delta_m=max(math.hypot(r['east_m']-alt[r['id']]['east_m'],
                                  r['north_m']-alt[r['id']]['north_m']) for r in zero),
                zero_delta_height_m=max(abs(r['apogee_m']-alt[r['id']]['apogee_m']) for r in zero))


def analyze(root=STUDY):
    results=dict(auc=holdout(root),crossflow=variants(root))
    (root/'diagnosis.json').write_text(json.dumps(results,indent=2,allow_nan=False)+'\n')


if __name__=='__main__': analyze()

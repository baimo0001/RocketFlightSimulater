"""Case-paired, configuration-block summaries for model comparison and reference checks."""
import argparse
import csv
import json
import math
from pathlib import Path
import numpy as np

from tools.rail_coefficients import csvfile,sha,require
from tools.rail_complement import prior
from tools.rail_reference_steps import LEVELS

BANDS=(('lt12',0,12),('12to20',12,20),('lt20',0,20),('20to25',20,25),('ge25',25,90),
       ('25to40',25,40),('40to45',40,45),('ge45',45,90),('all',0,90))


def read(path):
    with path.open(encoding='utf-8-sig') as stream:
        return list(csv.DictReader(stream))


def stats(x):
    return dict(mean=float(np.mean(x)),med=float(np.median(x)),p95=float(np.percentile(x,95)),
                maximum=float(np.max(x)),minimum=float(np.min(x)))


def block_ci(values,configs):
    labels=np.unique(configs)
    counts=np.array([sum(configs==c) for c in labels])
    sums=np.array([np.sum(values[configs==c]) for c in labels])
    rng=np.random.default_rng(20261215)
    idx=rng.integers(0,len(labels),(20000,len(labels)))
    draws=np.sum(sums[idx],axis=1)/np.sum(counts[idx],axis=1)
    lo,hi=np.percentile(draws,[2.5,97.5])
    return dict(cfg_n=len(labels),cfg_min=min(sums/counts),cfg_max=max(sums/counts),
                ci025=lo,ci975=hi,cfg_equal=np.mean(sums/counts))


def compensation(out):
    rows=read(out/'横流阻尼配对.csv')
    a=np.array([float(r['angle_deg']) for r in rows])
    c=np.array([r['config'] for r in rows])
    v={k:np.array([float(r[k]) for r in rows]) for k in list(rows[0])[5:]}
    require(len(set(r['id'] for r in rows))==len(rows)==200,'rows')
    require(np.allclose(v['interaction_pp'],-v['observed_minus_prediction_pp'],rtol=0,atol=1.e-12),'interaction')
    data=[]
    for label,lo,hi in BANDS:
        g=(a>=lo)&(a<hi)
        value=v['interaction_pp'][g]
        row=dict(band=label,n=int(sum(g)),**block_ci(value,c[g]),
                 noX_lower=int(sum(v['D_without_X_pp'][g]<0)),X_lower=int(sum(v['D_with_X_pp'][g]<0)),
                 observed_negative=int(sum(v['noX_D'][g]<0)),int_abs_le05=int(sum(abs(value)<=.5)),
                 int_abs_le1=int(sum(abs(value)<=1.)))
        for k,x in {**v,'int_abs':abs(v['interaction_pp'])}.items():
            row.update({k+'_'+m:num for m,num in stats(x[g]).items()})
        data.append(row)
    csvfile(out/'配对分组与交互.csv',data)
    return data


def compare(prev,r):
    ex,ny,h=(float(prev[k]) for k in ['ref_east_m','ref_north_m','ref_apogee_m'])
    e,n,alt=(float(prev[k]) for k in ['east_m','north_m','apogee_m'])
    east,north,ap=(float(r[k]) for k in ['east_m','north_m','apogee_m'])
    radius=math.hypot(ex,ny)
    v0=math.hypot(e-ex,n-ny)
    v=math.hypot(e-east,n-north)
    ref_dist=math.hypot(east-ex,north-ny)
    pct=100*v/math.hypot(east,north)
    hpct=100*(alt/ap-1)
    require(abs(100*v0/radius-float(prev['vector_pct']))<1.e-10 and
            abs(ref_dist-float(r['ref_move_m']))<1.e-10 and
            abs(v0-v)<=ref_dist+1.e-9,'norms')
    return dict(app_vector_pct=pct,app_height_pct=hpct,newpass=int(pct<=1. and abs(hpct)<=1.),
                norm_shift_pct=100*ref_dist/radius,ratio_to_old_gap_pct=100*ref_dist/max(v0,1.e-12))


def convergence(old,out):
    original=prior(old)
    raw=read(out/'参考复算逐次.csv')
    meta=json.loads((out/'参考复算环境.json').read_text())
    require(sha(out/'参考复算逐次.csv')==meta['results_sha'] and meta['old_table']==sha(old/'全因子1600次.csv'),'data')
    keyed={(r['id'],r['level']):r for r in raw}
    require(len(raw)==len(keyed)==800,'reference runs')
    ids=sorted(set(r['id'] for r in raw))
    pairs=[]
    for k in ids:
        r=original[k,'111']
        p0=bool(float(r['vector_pct'])<=1 and abs(float(r['height_bias_pct']))<=1)
        row=dict(id=k,config=k.split('_')[1],rail_m=r['rail_m'],wind_m_s=r['wind_m_s'],angle_deg=float(r['alpha_exit_deg']),
                 oldpass=int(p0),old_gap_pct=float(r['vector_pct']),old_height_pct=float(r['height_bias_pct']))
        radius=math.hypot(float(r['ref_east_m']),float(r['ref_north_m']))
        for level,(t,angle) in LEVELS.items():
            ref=keyed[k,level]
            require(abs(float(ref['time_set_s'])-t)<1.e-12 and abs(float(ref['angle_set_deg'])-angle)<1.e-9
                    and bool(int(ref['old_pass']))==p0 and ref['input_sha']==r['reference_hash'],'mismatch',k)
            row.update({level+'_'+key:v for key,v in compare(r,ref).items()})
            for key in ['ref_move_m','ref_h_change_pct','ref_exit_delta_ms','ref_speed_delta_pct','ref_shift_signed_pct',
                        'max_axis_deg','max_free_s','n_free']:
                row[level+'_'+key]=float(ref[key])
        for i,j in [('source','angle'),('source','mid'),('mid','fine'),('source','fine')]:
            ra,rb=keyed[k,i],keyed[k,j]
            row[i+'_'+j+'_pct']=100*math.hypot(float(rb['east_m'])-float(ra['east_m']),
                                            float(rb['north_m'])-float(ra['north_m']))/radius
            row[i+'_'+j+'_height_pct']=100*abs(float(rb['apogee_m'])-float(ra['apogee_m']))/float(r['ref_apogee_m'])
        pairs.append(row)
    csvfile(out/'参考变化与全开残差.csv',pairs)
    def ar(k):
        return np.array([r[k] for r in pairs])
    a=ar('angle_deg')
    orig=ar('oldpass')==1
    require(sum(orig)==154 and len(orig)==200,'frozen groups')
    groups={'fail46':~orig,'pass154':orig,**{name:(a>=lo)&(a<hi) for name,lo,hi in BANDS}}
    data=[]
    for group,g in groups.items():
        record=dict(group=group,n=int(sum(g)),oldpass=int(sum(orig[g])),
                    moved_over_1=int(sum(ar('fine_norm_shift_pct')[g]>1)),
                    up=int(sum((~orig[g])&(ar('fine_newpass')[g]==1))),
                    down=int(sum(orig[g]&(ar('fine_newpass')[g]==0))),
                    smaller_last=int(sum(ar('mid_fine_pct')[g]<ar('source_mid_pct')[g])),
                    largest_move_id=pairs[np.argmax(np.where(g,ar('fine_norm_shift_pct'),-1))]['id'])
        for level in LEVELS:
            record[level+'_newpass']=int(sum(ar(level+'_newpass')[g]))
        for k in list(pairs[0])[6:]:
            if k.endswith('newpass'):continue
            x=ar(k)[g]
            if k.endswith(('height_pct','h_change_pct','exit_delta_ms','speed_delta_pct')):x=abs(x)
            record.update({k+'_'+metric:n for metric,n in stats(x).items()})
        data.append(record)
    csvfile(out/'参考变化分组.csv',data)
    return data


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--old',required=True,type=Path)
    p.add_argument('--out',required=True,type=Path)
    opt=p.parse_args()
    res=compensation(opt.out)
    for r in res[:3]:
        print(r['band'],*[round(r[k],5) for k in ('interaction_pp_mean','ci025','ci975','int_abs_med','int_abs_p95','int_abs_maximum')])
    conv=convergence(opt.old,opt.out)
    for r in conv:
        print(r['group'],*[round(r[k],6) for k in ('n','oldpass','fine_newpass','fine_norm_shift_pct_med','fine_norm_shift_pct_p95',
            'fine_norm_shift_pct_maximum','fine_ref_h_change_pct_maximum','old_gap_pct_mean','fine_app_vector_pct_mean')],r['largest_move_id'])


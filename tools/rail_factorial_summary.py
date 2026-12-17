"""Paired summaries of the archived balanced D x F x M software-only experiment."""
import argparse
import csv
import json
from itertools import combinations
from pathlib import Path
import numpy as np
from tools.rail_factorial import CODES, gate_factor, pitch_damp
from tools.rail_coefficients import csvfile,require,sha,HERE
from tools.rail_analysis import main_rows

ORDER=('000','100','010','001','110','101','011','111')
EFFECTS=('D','F','M','DF','DM','FM','DFM')
BANDS=(('all',0.,90.),('lt12',0.,12.),('12to20',12.,20.),('20to25',20.,25.),
       ('25to40',25.,40.),('40to45',40.,45.),('ge45',45.,90.))


def full_contrast(array,term):
    """Per paired case. Main effect averages 4 on-off pairs. Higher terms
    are differences of differences averaged over remaining switch settings."""
    indexes=['DFM'.index(k) for k in term]
    signs=np.prod([[2*int(code[i])-1 for i in indexes] for code in CODES],axis=1)
    return np.asarray(array)@signs/(2**(3-len(term)))


def stats(g,y,vector,metres,h,limit):
    a=abs(y[g])
    v=vector[g]
    hh=abs(h[g])
    return dict(n=int(g.sum()),signed_mean_pct=y[g].mean(),signed_med_pct=np.median(y[g]),
                mae_pct=a.mean(),med_abs_pct=np.median(a),p90_abs_pct=np.percentile(a,90),
                p95_abs_pct=np.percentile(a,95),max_abs_pct=a.max(),
                within1=int(sum(a<=1)),gt5=int(sum(a>5)),landing_excess=int(sum(limit[g])),
                vec_mean_m=metres[g].mean(),vec_mae_pct=v.mean(),vec_max_pct=v.max(),
                vec_within1=int(sum(v<=1)),height_mae_pct=hh.mean(),height_max_pct=hh.max(),
                height_within1=int(sum(hh<=1)),joint_within1=int(sum((v<=1)&(hh<=1))))


def verify_coefficients(out,coefficient_cache):
    audit=json.loads((coefficient_cache/'verified.json').read_text())
    for k,p in [('data','all.npz'),('cases','cases.json')]:
        require(sha(coefficient_cache/p)==audit[k+'_sha256'],p)
    x=dict(np.load(coefficient_cache/'all.npz'))
    cs=json.loads((coefficient_cache/'cases.json').read_text())
    with (out/'质量与惯量逐工况.csv').open(encoding='utf-8-sig') as fp:
        lookup={r['id']:r for r in csv.DictReader(fp)}
    coeff=np.array([float(lookup[c['id']]['or_multiplier']) for c in cs])[x['case_idx']]
    rate=x['pitch_rate_rad_s']
    cap=x['or_cm_static']+x['or_cn']*x['or_cg_m']/x['diameter_m']
    damp=np.fromiter((pitch_damp(*args) for args in zip(coeff,rate,x['air_m_s'],cap,x['transverse_m_s'])),float)
    delta=abs(damp-x['or_damp'])
    factor=np.array([gate_factor(m,a) for m,a in zip(x['mach'],np.radians(x['alpha_deg']))])
    require(np.max(abs(factor-x['or_lift_factor']))<1.e-12,'OR lift check')
    return dict(n=len(damp),damping_projection_rel_l2_pct=100*np.linalg.norm(delta)/np.linalg.norm(x['or_damp']),
                damping_projection_max_coeff=delta.max(),damping_projection_p99_coeff=np.percentile(delta,99),
                m_gated_states=int(sum(factor<1)),m_gated_cases=len(np.unique(x['case_idx'][factor<1])))


def load_records(root,out):
    info=json.loads((out/'运行记录.json').read_text())
    require(sha(out/'全因子1600次.csv')==info['output_sha256'] and info['landed']==1600,'run integrity')
    with (out/'全因子1600次.csv').open(encoding='utf-8-sig') as f:
        written=list(csv.DictReader(f))
    keys=sorted(set(r['id'] for r in written))
    records={}
    checks=dict(input_matches=0,path_matches=0,times_monotone=0,landing_matches=0)
    for r in written:
        k,c=r['id'],r['mode'][-3:]
        row=json.loads((root/c/(k+'.json')).read_text())
        require(all(str(row[name])==value for name,value in r.items()),'export mismatch',k,c)
        require(row['experiment_hash']==info['experiment_hash'],k)
        path=root/c/(k+'.npz')
        require(sha(path)==r['path_hash'],k,c)
        with np.load(path) as data:
            a=data['states']
        require(np.all(np.diff(a[:,0])>0) and len(a)==row['samples'] and abs(a[-1,3])<1e-7,k,c,'trace')
        require(abs(a[-1,1]-row['east_m'])<1.e-6 and abs(a[-1,2]-row['north_m'])<1.e-6,k,c,'touchdown')
        checks['landing_matches']+=1
        checks['path_matches']+=1
        checks['times_monotone']+=1
        records[k,c]=row
    base={r['id']:r for r in main_rows() if r['wind_m_s']>0}
    require(len(keys)==len(base)==200 and len(records)==1600,'complete paired sample')
    for key in keys:
        b=base[key]
        for code in CODES:
            r=records[key,code]
            require(r['alpha_exit_deg']==b['proxy_deg'] and
                    all(r[k]==b[k] for k in ('ref_east_m','ref_north_m','ref_apogee_m','rail_m','wind_m_s')) and
                    r['input_hash']==records[key,'000']['input_hash'] and
                    r['reference_hash']==records[key,'000']['reference_hash'],'pairing')
            checks['input_matches']+=1
    def field(name):
        return np.array([[records[k,c][name] for c in CODES] for k in keys])
    checks.update(repro_m=field('vs_existing_cross_m')[:,0].max(),
                  repro_height_m=abs(field('vs_existing_cross_h_m')[:,0]).max(),
                  max_exit_dt_s=np.ptp(field('t_exit'),axis=1).max(),
                  max_exit_dv_m_s=np.ptp(field('v_exit_m_s'),axis=1).max(),
                  max_step_fraction=field('rotation_step_fraction').max(),
                  total_samples=int(field('samples').sum()))
    return keys,records,base,checks,field


def summarize(root,out,coefficient_cache):
    keys,records,base,checks,field=load_records(root,out)
    checks.update(verify_coefficients(out,coefficient_cache))
    cfg=np.array([k.split('_')[1] for k in keys])
    codes={code:i for i,code in enumerate(CODES)}
    angle=field('alpha_exit_deg')[:,0]
    bands={label:(angle>=lo)&(angle<hi) for label,lo,hi in BANDS}
    require(sum(np.array(list(bands.values()))[1:]).min()==1 and sum(g.sum() for g in list(bands.values())[1:])==200,'bins')
    y=field('along_pct')
    vec,meter,high,excess=(field(k) for k in ('vector_pct','vector_error_m','height_bias_pct','landing_10'))
    bcols=[np.array([base[k][name] for k in keys]) for name in
           ('along_pct','vector_pct','vector_error_m','height_bias_pct','landing_10')]
    levels=[]
    effects=[]
    pairs=[]
    per_case=[]
    for i,k in enumerate(keys):
        row=dict(id=k,config=cfg[i],rail_m=base[k]['rail_m'],wind_m_s=base[k]['wind_m_s'],
                 alpha_exit_deg=angle[i],baseline_pct=bcols[0][i])
        for name,j in codes.items():
            row['pct_'+name]=y[i,j]
        for obj,array in [('signed',y),('absolute',abs(y))]:
            for term in EFFECTS:
                row[obj+'_'+term+'_pp']=full_contrast(array,term)[i]
        row.update(full_vec_pct=vec[i,-1],full_height_pct=high[i,-1],full_vec_m=meter[i,-1],
                   full_m_boost_n=records[k,'111']['gate_boost_n'],full_m_coast_n=records[k,'111']['gate_coast_n'])
        per_case.append(row)
    for label,g in bands.items():
        ncfg=len(set(cfg[g]))
        levels.append(dict(band=label,mode='baseline',n_cfg=ncfg,**stats(g,*bcols)))
        for name in ORDER:
            j=codes[name]
            levels.append(dict(band=label,mode='DFM_'+name,n_cfg=ncfg,**stats(g,*[q[:,j] for q in (y,vec,meter,high,excess)])))
        for term in EFFECTS:
            row=dict(band=label,effect=term,n=int(g.sum()),n_cfg=ncfg)
            for obj,array in [('signed',y),('absolute',abs(y)),('vector',vec),('altitude_abs',abs(high))]:
                change=full_contrast(array,term)
                means=[change[g&(cfg==c)].mean() for c in sorted(set(cfg[g]))]
                row.update({obj+'_mean_pp':np.mean(change[g]),obj+'_med_pp':np.median(change[g]),
                            obj+'_cfg_equal_pp':np.mean(means),obj+'_cfg_decrease':int(sum(np.array(means)<0))})
            effects.append(row)
        for a,b in [('000','100'),('000','010'),('000','001'),('011','111'),('101','111'),
                    ('110','111'),('100','110'),('000','111')]:
            va,vb=y[g,codes[a]],y[g,codes[b]]
            pairs.append(dict(band=label,before='DFM_'+a,after='DFM_'+b,n=len(va),
                              signed_shift_pp=(vb-va).mean(),med_shift_pp=np.median(vb-va),
                              mae_shift_pp=(abs(vb)-abs(va)).mean(),improved=int(sum(abs(vb)<abs(va)-1.e-8)),
                              worse=int(sum(abs(vb)>abs(va)+1.e-8)),worse_over1=int(sum(abs(vb)>abs(va)+1))))
    gate_stats=[]
    for c in ORDER:
        j=codes[c]
        for label,g in bands.items():
            b=field('gate_boost_n')[g,j]>0
            h=field('gate_coast_n')[g,j]>0
            gate_stats.append(dict(mode='DFM_'+c,band=label,n=len(b),boost=int(b.sum()),post_burnout=int(h.sum()),
                                  both=int(sum(b&h)),only_post_burnout=int(sum(h&~b)),neither=int(sum(~(b|h)))))
    for name,rows in [('分组与总体',levels),('因子效应与交互',effects),('配对变化',pairs),('逐工况八组对照',per_case),
                      ('低马赫条件覆盖',gate_stats)]:
        csvfile(out/(name+'.csv'),rows)
    (out/'结果校验.json').write_text(json.dumps(checks,indent=2))
    return levels,effects,pairs,per_case,gate_stats,checks


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('root','out','coefficient_cache'):
        parser.add_argument('--'+name,required=True,type=Path)
    levels,_,_,_,_,checks=summarize(**vars(parser.parse_args()))
    print(checks)
    for row in levels[:9]:
        print(row['mode'],*[round(row[k],4) for k in ('signed_med_pct','mae_pct','p95_abs_pct','max_abs_pct','within1','gt5','landing_excess','joint_within1')])


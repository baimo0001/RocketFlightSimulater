"""Complete within-case design. All responses are signed along-wind differences in percentage points."""
from itertools import combinations,product
import numpy as np
from tools.rail_nose_events import verified,cohorts,read,csvfile,prior,env,require

LETTERS='DFMN'
CELLS=tuple(''.join(bits) for bits in product('01',repeat=4))

def difference(values,switches):
    # Average finite difference over the other factors. No factor-of-two convention.
    idx=[LETTERS.index(s) for s in switches]
    return sum(values[c]*np.prod([2*int(c[j])-1 for j in idx]) for c in CELLS)/2**(4-len(idx))

def split(a,b,c,d):
    # (linear,original jet), (linear,off), (reference,original jet), (reference,off)
    aero=((c-a)+(d-b))/2
    jet=((b-a)+(d-c))/2
    require(abs(d-a-aero-jet)<1e-10,'damping closure')
    return dict(linear_jet=a,linear_nojet=b,ref_jet=c,ref_nojet=d,
                aero_with_jet=c-a,aero_without_jet=d-b,remove_jet_linear=b-a,remove_jet_ref=d-c,
                joint=d-a,aero_order_avg=aero,remove_jet_order_avg=jet,interaction=d-b-c+a)

def stats(results,groupmap):
    cols=[k for k in results[0] if k not in ('id','config')]
    for group,ids in groupmap.items():
        u=[r for r in results if r['id'] in ids]
        for metric in cols:
            v=np.array([r[metric] for r in u],float)
            blocks=[np.mean([s[metric] for s in u if s['config']==c]) for c in sorted(set(r['config'] for r in u))]
            yield dict(group=group,metric=metric,n=len(u),n_config=len(blocks),mean=v.mean(),median=np.median(v),
                       min=min(v),max=max(v),p05=np.percentile(v,5),p95=np.percentile(v,95),n_gt0=int(sum(v>0)),
                       mean_abs=np.mean(abs(v)),max_abs=max(abs(v)),config_mean_min=min(blocks),config_mean_max=max(blocks))

def run():
    out=env('NOUT')
    cohorts_by_id=read(out/'开关N前后200组.csv')
    groups={}
    for row in cohorts_by_id:
        for g in cohorts(row):groups.setdefault(g,set()).add(row['id'])
    old=prior(env('OLD'))
    allcells={(k,s+'0'):dict(r,mode='DFMN_'+s+'0',N='0',jet=str(int(s[0]=='0'))) for (k,s),r in old.items()}
    for f in ['四项全开200组','其余七格1400组']:
        for r in verified(out/(f+'.csv')):
            allcells[r['id'],r['mode'][5:]]=r
    off={(r['id'],r['mode'][-4:]):r for r in verified(out/'横流关闭对照800组.csv')}
    damp={(r['id'],r['mode'][5:]):r for r in verified(out/'阻尼拆分800组.csv')}
    require(len(off)==len(damp)==800 and len(allcells)==3200,'factorial')
    keys=sorted(groups['all'])
    effects=[]; pairs=[]; jet={'000':[],'111':[]}
    desc={r['id']:r for r in read(out/'同开伞状态回放200组.csv')}
    decomp=[]
    for k in keys:
        bits=dict(id=k,config=k.split('_')[1])
        cells={c:allcells[k,c] for c in CELLS}
        v={c:float(r['along_pct']) for c,r in cells.items()}
        x={c:float(off[k,c]['along_pct']) for c in ('1010','1011','1110','1111')}
        require(len({(r['input_hash'],r['reference_hash']) for r in [*cells.values(),*[off[k,c] for c in x],
                *[r for (i,_),r in damp.items() if i==k]]})==1,k,'pairing')
        e=bits.copy()
        for s in range(1,5):
            for t in combinations(LETTERS,s):e[''.join(t)]=difference(v,t)
        for c in CELLS[::2]:e['N_at_'+c[:3]]=v[c[:3]+'1']-v[c]
        effects.append(e)
        pairs.append(dict(**bits,N_X1F1=v['1111']-v['1110'],N_X1F0=v['1011']-v['1010'],
                          N_X0F1=x['1111']-x['1110'],N_X0F0=x['1011']-x['1010'],
                          NF_X1=(v['1111']-v['1110'])-(v['1011']-v['1010']),
                          NF_X0=(x['1111']-x['1110'])-(x['1011']-x['1010']),
                          NX_F1=(v['1111']-v['1110'])-(x['1111']-x['1110']),
                          NX_F0=(v['1011']-v['1010'])-(x['1011']-x['1010']),
                          X1F1_N1=v['1111'],X1F0_N1=v['1011'],X0F1_N1=x['1111'],X0F0_N1=x['1011']))
        for code in jet:
            a=v['0'+code]; d=v['1'+code]
            b=float(damp[k,'0'+code+'-J']['along_pct']);c=float(damp[k,'1'+code+'+J']['along_pct'])
            jet[code].append(dict(**bits,**split(a,b,c,d)))
        decomp.append(dict(**bits,**{s:float(a) for s,a in desc[k].items() if s.endswith('_pp') or s in
                             ('own_duration_s','matched_duration_s','app_self_error_m')}))
    csvfile(out/'四因子3200组.csv',[allcells[k,c] for k in keys for c in CELLS])
    for label,rows in [('四因子效应',effects),('横流尾翼交互',pairs),('阻尼归因_FMN000',jet['000']),
                       ('阻尼归因_FMN111',jet['111']),('开伞分解',decomp)]:
        csvfile(out/(label+'逐组.csv'),rows)
        summary=list(stats(rows,groups))
        csvfile(out/(label+'统计.csv'),summary)
        print(label)
        for g in ['lt12','fail_no_tumble','all']:
            print(g, ' '.join(f"{r['metric']}={r['mean']:.4f}" for r in summary if r['group']==g and
              r['metric'] in ('joint','aero_order_avg','remove_jet_order_avg','interaction','N','NF','NM','ND',
             'DN','FN','MN','N_at_000','N_at_111','NF_X1','NX_F1','X1F1_N1','X1F0_N1','X0F1_N1','X0F0_N1',
             'before_deploy_pp','matched_start_pp','entry_state_pp','landing_pp','descent_pp')))
    cells=[]
    for g,ids in groups.items():
        for c in CELLS:
            rows=[allcells[k,c] for k in sorted(ids)]
            v,h,a=[np.array([float(r[col]) for r in rows]) for col in ['vector_pct','height_bias_pct','along_pct']]
            cells.append(dict(group=g,mode='DFMN_'+c,n=len(rows),passed=int(sum((v<=1)&(abs(h)<=1))),
                              mean_signed_pct=np.mean(a),median_signed_pct=np.median(a),positive=int(sum(a>0)),
                              mean_vector_pct=np.mean(v),p95_vector_pct=np.percentile(v,95),max_vector_pct=max(v),
                              mean_height_abs_pct=np.mean(abs(h)),max_height_abs_pct=max(abs(h))))
    csvfile(out/'十六格分组.csv',cells)

if __name__=='__main__':run()


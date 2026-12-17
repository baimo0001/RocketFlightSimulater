"""Frozen historical cohorts. Compare the fourth switch through event-aligned trajectories."""
import json, numpy as np
from tools.rail_full_stages import aligned_row,archived,E
from tools.rail_factorial import load_grid
from tools.rail_complement import prior
from tools.rail_complement_summary import read
from tools.rail_coefficients import csvfile,require,sha
from tools.rail_nose_runs import env

def verified(table):
    stamp=json.loads(table.with_suffix('.json').read_text())
    require(sha(table)==stamp['table_sha256'],'changed',str(table))
    return read(table)

def cohorts(r):
    yield 'all'
    flip=int(r['tumble'])
    fail=int(float(r['fail']))
    yield 'tumble' if flip else 'no_tumble'
    yield ('fail_' if fail else 'pass_')+('tumble' if flip else 'no_tumble')
    yield 'fail' if fail else 'pass'
    v=float(r['alpha_exit_deg'])
    for key,lo,hi in [('lt12',0,12),('12to20',12,20),('lt20',0,20),('20to25',20,25),
                      ('25to40',25,40),('ge25',25,90),('40to45',40,45),('ge45',45,90)]:
        if lo<=v<hi:yield key
    yield 'config_'+r['config']

def summary(rows):
    by={}
    for row in rows:
        for c in cohorts(row):by.setdefault(c,[]).append(row)
    for key,group in by.items():
        def col(k):return np.array([float(r[k]) for r in group])
        a,b=col('land_cum_pp'),col('new_land_cum_pp')
        result=dict(group=key,n=len(group),old_pass=int(sum(col('fail')==0)),new_pass=int(sum(col('new_fail')==0)),
                    converted=int(sum((col('fail')==1)&(col('new_fail')==0))),
                    new_failures=int(sum((col('fail')==0)&(col('new_fail')==1))),
                    neg_to_pos=int(sum((a<0)&(b>0))),pos_to_neg=int(sum((a>0)&(b<0))),
                    pos=int(sum(b>0)),worse_abs=int(sum(abs(b)>abs(a))),
                    worse_vec=int(sum(col('new_vector_pct')>col('vector_pct'))),
                    largest_worsening_pp=max(col('new_vector_pct')-col('vector_pct')),
                    min_signed=min(b),max_signed=max(b))
        for tag in ('','new_'):
            for name in ('vector_pct','height_pct','half_dv_ms','burnout_dv_ms','half_cum_m',
                         'burnout_cum_m','apogee_cum_m','deploy_cum_m','land_cum_m','land_cum_pp','after_apo_pp'):
                x=col(tag+name)
                for f,v in [('median',np.median(x)),('abs_median',np.median(abs(x))),('abs_mean',np.mean(abs(x))),
                            ('abs_p95',np.percentile(abs(x),95)),('abs_max',max(abs(x)))]:
                    result[tag+name+'_'+f]=v
        yield result

def pair():
    ex,old,out,hist,trace=env('EX'),env('OLD'),env('NOUT'),env('NEW'),env('NR')/'runs'/'1111'
    past=prior(old)
    src=hist/'事件与阶段逐组.csv'
    require(sha(src)==json.loads((hist/'清点.json').read_text())['files'][src.name],'archive hash')
    previous={r['id']:r for r in read(src)}
    grid=load_grid(ex,old)
    new={r['id']:r for r in verified(out/'四项全开200组.csv')}
    require(set(new)==set(previous)==set(grid),'scope')
    steps=[]; paired=[]
    for k in sorted(grid):
        now=new[k]; saved=previous[k]; before=past[k,'111']
        current=aligned_row(k,now,grid[k][0],archived(ex,k),trace/(k+'.npz'))
        require(all(str(current[m])==saved[m] for m in ('tumble','events_sha','states_sha','deploy_sha')) and
                current['app_sha']==now['path_hash'] and saved['app_sha']==before['path_hash'],k,'unmatched')
        require(abs(float(now['along_pct'])-current['land_cum_pp'])<1e-7 and
                abs(float(before['along_pct'])-float(saved['land_cum_pp']))<1e-7,k)
        steps.append(current)
        row={s:saved[s] for s in ('id','config','rail_m','wind_m_s','alpha_exit_deg','tumble')}
        cols=['fail','vector_pct','height_pct','after_apo_pp']+[e+'_'+s for e in E for s in ('dv_ms','cum_m','cum_pp','incr_m')]
        for s in cols:
            row[s]=int(saved[s]) if s=='fail' else float(saved[s])
            row['new_'+s]=current[s]
        row['change_pp']=current['land_cum_pp']-row['land_cum_pp']
        row['neg_to_pos']=int(row['land_cum_pp']<0<current['land_cum_pp'])
        row['worse_vector']=int(current['vector_pct']>row['vector_pct'])
        paired.append(row)
    csvfile(out/'四开关事件逐组.csv',steps)
    csvfile(out/'开关N前后200组.csv',paired)
    groups=list(summary(paired))
    csvfile(out/'开关N前后分组.csv',groups)
    for r in groups:
        if r['group'].startswith('config'):continue
        print(r['group'],r['n'],r['old_pass'],r['new_pass'],r['neg_to_pos'],r['pos'],r['worse_vec'],
              *[round(r[k],6) for k in ('half_dv_ms_median','new_half_dv_ms_median','new_half_dv_ms_abs_median',
              'new_half_dv_ms_abs_max','new_burnout_dv_ms_median','new_land_cum_pp_median',
              'vector_pct_abs_mean','new_vector_pct_abs_mean','new_vector_pct_abs_max','new_height_pct_abs_max')])

if __name__=='__main__':pair()


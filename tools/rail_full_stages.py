"""Read-only checks on archived model-rocket simulation outputs, with event-time alignment."""
import argparse
import json
from pathlib import Path
import numpy as np
from tools.rail_coefficients import csvfile, require, sha
from tools.rail_complement import prior
from tools.rail_complement_summary import read
from tools.rail_factorial import load_grid
from tools.rail_comparison import read_trace,ref_events
from tools.rail_phases import downwind

E=('exit','half','burnout','apogee','deploy','land')
O=('LAUNCHROD','BURNOUT','APOGEE','RECOVERY_DEVICE_DEPLOYMENT','GROUND_HIT')

def events(t):
    z=np.insert(t,1,t[0]+.5)
    require(np.all(np.diff(z)>0),'event order',z)
    return z

def archived(ex,k):
    paths=[ex/s/k for s in ('main','corners') if (ex/s/k).is_dir()]
    require(len(paths)==1,k)
    return paths[0]

def loc(a,t):
    # Direct event samples except for the half-second point and scheduled burnout. Check every bracket.
    grid=a[:,0]
    require(np.all(np.diff(grid)>0) and grid[0]<=min(t) and grid[-1]+1.e-8>=max(t),'coverage')
    j=np.clip(np.searchsorted(grid,t),1,len(grid)-1)
    diff=np.minimum(abs(grid[j-1]-t),abs(grid[j]-t))
    gap=np.where(diff<1.e-8,0.,grid[j]-grid[j-1])
    require(np.max(gap)<.010001 and max(np.delete(gap,[1,2]))==0.,'archive gaps',gap)
    return np.stack([np.interp(t,grid,a[:,i]) for i in (1,2,4,5)],axis=1),gap

def aligned_row(k,rec,base,root,trace):
    ev=ref_events(root)
    peak=ev['APOGEE']
    deploy=read_trace(root,'deployment-states.csv')[0]
    tr=events([ev[e] for e in O])
    due=tr[4]
    tr[4]=deploy[0]
    require(0<=tr[4]-due+1e-9<1. and (not 'TUMBLE' in ev or peak<=ev['TUMBLE']<=due),'deploy',k)
    ta=events([float(rec['t_'+e]) for e in E if e!='half'])
    ar=read_trace(root,'states.csv')
    sr,rgap=loc(ar,tr)
    require(np.max(abs(sr[4]-deploy[[1,2,4,5]]))<1.e-7,k,'deployment')
    with np.load(trace) as npz:
        arr=npz['states']
        require(list(npz['fields'][:6])==['time_s','east_m','north_m','altitude_m','velocity_east_m_s','velocity_north_m_s'],k)
        sa,agap=loc(arr,ta)
    wind=downwind(base['from_deg'])
    pa,pr=sa[:,:2]@wind,sr[:,:2]@wind
    va,vr=sa[:,2:]@wind,sr[:,2:]@wind
    radius=float(rec['reference_radius_m'])
    gap=pa-pr
    step=np.diff(np.r_[0.,gap])
    require(abs(gap[-1]-float(rec['along_error_m']))<1e-6 and abs(gap[0])<1e-7,k,'landing or exit')
    require(abs(radius-np.linalg.norm(sr[-1,:2]))<1e-6,k,'denominator')
    # Co-moving coordinates distinguish time in a uniform wind from relative drift.
    speed=base['wind_m_s']
    dt=np.diff(np.r_[0.,ta-tr])
    norm=100./radius
    out=dict(id=k,config=k.split('_')[1],rail_m=base['rail_m'],wind_m_s=speed,alpha_exit_deg=base['proxy_deg'],
             tumble=int('TUMBLE' in ev),fail=int(float(rec['vector_pct'])>1. or abs(float(rec['height_bias_pct']))>1.),
             ref_radius_m=radius,ref_deploy_scheduled_s=due,ref_deploy_lag_s=tr[4]-due,
             ref_half_bracket_s=rgap[1],app_half_bracket_s=agap[1],ref_burn_bracket_s=rgap[2],app_burn_bracket_s=agap[2],vector_pct=float(rec['vector_pct']),
             height_pct=float(rec['height_bias_pct']),app_sha=sha(trace),states_sha=sha(root/'states.csv'),
             events_sha=sha(root/'events.csv'),deploy_sha=sha(root/'deployment-states.csv'))
    for i,e in enumerate(E):
        vals=dict(app_s=ta[i],ref_s=tr[i],app_m=pa[i],ref_m=pr[i],app_ms=va[i],ref_ms=vr[i],
                  dv_ms=va[i]-vr[i],cum_m=gap[i],incr_m=step[i],cum_pp=gap[i]*norm,
                  incr_pp=step[i]*norm,wind_time_m=speed*dt[i],air_incr_m=step[i]-speed*dt[i])
        out.update({e+'_'+n:float(v) for n,v in vals.items()})
    out.update(closure_m=float(abs(sum(step)-gap[-1])),overlap_sign=int(gap[3]*gap[-1]>0),
               apo_ratio=float(gap[3]/gap[-1]) if out['fail'] else '',
               after_apo_m=float(gap[-1]-gap[3]),after_apo_pp=float((gap[-1]-gap[3])*norm),
               apo_abs_gt_after=int(abs(gap[3])>abs(gap[-1]-gap[3])),
               gate_coast=int(float(rec['gate_coast_n'])>0))
    return out

def slices(rows):
    fail=np.array([r['fail']==1 for r in rows])
    flip=np.array([r['tumble']==1 for r in rows])
    angles=np.array([r['alpha_exit_deg'] for r in rows])
    groups={'all':np.ones(len(fail),dtype=bool),'no_tumble':~flip,'fail_no_tumble':fail&~flip,
            'pass_no_tumble':~fail&~flip,'tumble':flip,'fail_tumble':fail&flip,'pass_tumble':~fail&flip,
            'fail_all':fail,'pass_all':~fail}
    for name,lo,hi in [('lt12',0,12),('lt20',0,20),('20to25',20,25),('25to40',25,40),('ge25',25,90),('ge40',40,90)]:
        g=(angles>=lo)&(angles<hi)
        groups[name]=g
        groups[name+'_no_tumble']=g&~flip
        if (g&~flip&fail).any():groups[name+'_fail_no_tumble']=g&~flip&fail
    return groups

def aggregate(rows):
    out=[]
    for name,g in slices(rows).items():
        a=[r for r,y in zip(rows,g) if y]
        if not a:continue
        for e in E:
            rec=dict(group=name,event=e,n=len(a),fail=sum(r['fail'] for r in a),flip=sum(r['tumble'] for r in a),
                     configs=len(set(r['config'] for r in a)))
            for col in ['cum_m','cum_pp','incr_m','incr_pp','dv_ms','air_incr_m','wind_time_m']:
                z=np.array([r[e+'_'+col] for r in a])
                rec.update({col+'_mean':z.mean(),col+'_median':np.median(z),col+'_abs_median':np.median(abs(z)),
                            col+'_abs_p95':np.percentile(abs(z),95),col+'_negative':int(sum(z<0))})
            x=np.array([r[e+'_cum_pp'] for r in a])
            y=np.array([r['land_cum_pp'] for r in a])
            rec.update(same_sign=int(sum(x*y>0)),abs_gt_after=int(sum(abs(x)>abs(y-x))),
                       abs_increment_after_median_pp=np.median(abs(y-x)),
                       final_ratio_median=np.median(x/y) if rec['fail']==len(a) else '',
                       past_half=int(sum(x/y>=.5)) if rec['fail']==len(a) else '')
            out.append(rec)
    return out

def run(ex,old,prev,fd,cq,out):
    table=prior(old)
    grid=load_grid(ex,old)
    refmeta=json.loads((prev/'参考复算环境.json').read_text())
    require(refmeta['old_table']==sha(old/'全因子1600次.csv') and sha(prev/'参考复算逐次.csv')==refmeta['results_sha'],'ref table')
    step={r['id']:r for r in read(prev/'参考复算逐次.csv') if r['level']=='source'}
    special={r['id']:r for r in read(prev/'翻滚事件与步长复查.csv') if r['level']=='source'}
    prop=json.loads((cq/'verified.json').read_text())
    require(prop['cases_sha256']==sha(cq/'cases.json'),'coefficient log')
    recorded={r['id']:r for r in json.loads((cq/'cases.json').read_text())}
    stages=[]; flips=[]; mix=[]
    for k,(base,_,_,_,refhash) in grid.items():
        rec=table[k,'111']
        root=archived(ex,k)
        ev=ref_events(root)
        trace=fd/'runs/111'/(k+'.npz')
        require(sha(trace)==rec['path_hash'] and refhash==rec['reference_hash']==step[k]['input_sha'],k,'reference')
        for f,key in [('states','states_sha256'),('events','events_sha256'),('rail','rail_sha256')]:
            require(sha(root/(f+'.csv'))==recorded[k][key],k,'original',f)
        r=aligned_row(k,rec,base,root,trace)
        stages.append(r)
        require(int(step[k]['old_pass'])+r['fail']==1,k,'cohort')
        nominal=float(step[k]['time_set_s'])
        peak_dt=float(step[k]['max_free_s'])
        flip='TUMBLE' in ev
        require((not flip and peak_dt<=nominal+1e-8) or
            (flip and int(special[k]['flip']) and abs(float(special[k]['t_flip_s'])-ev['TUMBLE'])<1e-7),k,'flip')
        if k in special:
            require(int(special[k]['flip'])==int(flip),k)
        flips.append(dict(id=k,config=r['config'],alpha_exit_deg=r['alpha_exit_deg'],fail=r['fail'],tumble=int(flip),
            peak_s=ev['APOGEE'],tumble_s=ev.get('TUMBLE',''),tumble_after_peak_s=ev['TUMBLE']-ev['APOGEE'] if flip else '',
            deploy_due_s=ev['RECOVERY_DEVICE_DEPLOYMENT'],deploy_actual_s=r['deploy_ref_s'],
            before_recovery_max_ms=peak_dt*1000,regular_max_ms=1000*float(special[k]['dt_max_rk_s']) if flip else 1000*peak_dt,
            tumble_pre_due_max_ms=1000*float(special[k]['dt_max_after_tumble_s']) if flip else '',
            old_vector_pct=r['vector_pct'],apogee_gap_m=r['apogee_cum_m'],land_gap_m=r['land_cum_m'],
            event_sha=r['events_sha'],step_sha=step[k]['result_sha']))
        for f,m in [('0','0'),('0','1'),('1','0'),('1','1')]:
            lin=table[k,'0'+f+m]; alt=table[k,'1'+f+m]
            av,bv=[float(q['along_pct']) for q in (lin,alt)]
            pa,pb=[np.array([float(q['east_m']),float(q['north_m'])]) for q in (lin,alt)]
            avg=(pa+pb)/2
            half=(pa-pb)/2
            mix.append(dict(id=k,config=r['config'],alpha_exit_deg=r['alpha_exit_deg'],tumble=int(flip),F=f,M=m,
                  original_pct=av,reference_pct=bv,mid_pct=(av+bv)/2,half_gap_pp=abs(av-bv)/2,
                  original_e_m=pa[0],original_n_m=pa[1],reference_e_m=pb[0],reference_n_m=pb[1],
                  mid_e_m=avg[0],mid_n_m=avg[1],sigma_form_m=np.linalg.norm(half),
                  between_ee_m2=half[0]**2,between_en_m2=half[0]*half[1],between_nn_m2=half[1]**2))
    require(len(stages)==200 and len(set(r['id'] for r in stages))==200 and sum(a['fail'] for a in stages)==46,'sample size')
    out.mkdir(exist_ok=True,parents=True)
    csvfile(out/'事件与阶段逐组.csv',stages)
    records=aggregate(stages)
    csvfile(out/'阶段分组.csv',records)
    csvfile(out/'翻滚清单.csv',flips)
    csvfile(out/'阻尼等权分歧.csv',mix)
    for g in ['fail_no_tumble','pass_no_tumble','fail_tumble','pass_tumble']:
        print(g)
        for x in records:
            if x['group']==g:
                print(x['event'],x['n'],*[round(x[n],4) for n in ('cum_pp_mean','cum_pp_median','incr_pp_mean','dv_ms_median','same_sign','abs_gt_after')],x['final_ratio_median'])
    for f,m in [('0','0'),('1','1')]:
        w=[r['half_gap_pp'] for r in mix if r['F']==f and r['M']==m and r['alpha_exit_deg']<12]
        print(f,m,np.mean(w),np.percentile(w,[5,50,95]))
    print('flip maxima',[(r['id'],r['before_recovery_max_ms'],r['tumble_pre_due_max_ms']) for r in flips if r['tumble']])
    print('worst',max(r['closure_m'] for r in stages))
    return stages

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ('ex','old','prev','fd','cq','out'):p.add_argument('--'+n,type=Path,required=True)
    run(**vars(p.parse_args()))


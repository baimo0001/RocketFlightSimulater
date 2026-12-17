"""Summarize the fixed-state comparison. Does not invoke any flight models."""
import argparse
import csv
import gzip
import json
from pathlib import Path
import shutil
import warnings
import zipfile

import numpy as np
from tools.rail_coefficients import (CN_MIN, CM_MIN, DAMP_MIN, HERE, safe_ratio,
                                     sha, require, csvfile, WINDOW)

BINS = np.array([0,2,5,9,12,15,20,25,30,35,40,45,50])
EXIT_BINS = np.array([0,12,20,30,45,60])


def metrics(x):
    a, d, cg = x['alpha_deg'],x['diameter_m'],x['or_cg_m']
    data = dict(mach=x['mach'], cg_diff_mm=(x['app_cg_m']-cg)*1000, cm_or=x['or_cm_static'],
                cn_or=x['or_cn'], cp_log_m=x['or_cp_log_m'], cp_eff_m=x['or_cp_eff_m'],
                cp_shift_cal=(x['or_cp_eff_m']-x['or_cp_log_m'])/d)
    for k in ('base','cross'):
        cp=x[k+'_cp_eff_m']
        data.update({
            'cn_'+k:safe_ratio(x[k+'_cn'],x['or_cn'],CN_MIN),
            'cm_'+k:safe_ratio(x[k+'_cm_static'],x['or_cm_static'],CM_MIN),
            'net_'+k:safe_ratio(x[k+'_cm_net'],x['or_cm_log'],CM_MIN),
            'cp_'+k:safe_ratio(cp,x['or_cp_eff_m'],.01),
            'cplog_'+k:safe_ratio(cp,x['or_cp_log_m'],.01),
            'delta_cp_'+k:(cp-x['or_cp_eff_m'])/d,
            'delta_cm_'+k:x[k+'_cm_static']-x['or_cm_static'],
            'delta_net_'+k:x[k+'_cm_net']-x['or_cm_log'],
            'delta_cn_'+k:x[k+'_cn']-x['or_cn'],
            'body_'+k:safe_ratio(x[k+'_body_cn'],x['or_body_cn'],CN_MIN),
            'cm_abs_'+k:x[k+'_cm_static'],
            'cn_abs_'+k:x[k+'_cn'],
            'cp_m_'+k:cp,
        })
    for k in ('aero','total'):
        data['damp_'+k]=safe_ratio(x['app_damp_'+k],x['or_damp'],DAMP_MIN)
        data['mag_'+k]=abs(x['app_damp_'+k])
    data.update(mag_or=abs(x['or_damp']),mag_jet=abs(x['app_damp_jet']),
                diff_damp=abs(x['app_damp_total']-x['or_damp']),
                fin=safe_ratio(x['app_fin_cn'],x['or_fin_cn'],CN_MIN),
                lift=safe_ratio(x['cross_lift_cn'],x['or_lift_cn'],CN_MIN),
                fin_delta=x['app_fin_cm']-x['or_fin_cm'],
                body_delta=x['cross_body_cm']-x['or_body_cm'],
                lift_delta=x['cross_lift_cm']-x['or_lift_cm'],
                nose_delta=x['base_body_cm']-x['or_nose_potential_cm'],
                cp_fin_mm=(x['app_fin_cp_m']-x['or_fin_cp_m'])*1000)
    return data


def grouped(values, ids):
    """Columnwise finite medians, including partially and fully missing columns."""
    order=np.argsort(ids,kind='stable')
    key,start=np.unique(ids[order], return_index=True)
    stops=np.r_[start[1:],len(ids)]
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', message='All-NaN slice encountered')
        arr=np.stack([np.nanmedian(values[order[i:j]],axis=0) for i,j in zip(start,stops)])
    return key,arr


def aggregate(x,cs,vals,edges,detail=False):
    idx=x['case_idx']
    group=np.searchsorted(edges,x['alpha_deg'],side='right')-1
    require(group.min()==0 and group.max()<len(edges)-1, 'bin coverage')
    names=list(vals)
    mat=np.column_stack(list(vals.values()))
    nc=len(cs)
    config,casecfg=np.unique([c['config'] for c in cs],return_inverse=True)
    ncfg=len(config)
    cb,caseval=grouped(mat,group*nc+idx)
    cfgb,cfgval=grouped(caseval, (cb//nc)*ncfg+casecfg[cb%nc])
    rows=[]
    configrows=[]
    for j,(lo,hi) in enumerate(zip(edges,edges[1:])):
        has=group==j
        case_mask=cb//nc==j
        cmask=cfgb//ncfg==j
        if not has.any():
            continue
        raw=mat[has]
        cm=cfgval[cmask]
        row=dict(lo_deg=int(lo),hi_deg=int(hi),n_states=int(has.sum()),n_cases=int(case_mask.sum()),n_cfg=int(cmask.sum()))
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', message='All-NaN slice encountered')
            quart=np.nanpercentile(cm,[25,50,75],axis=0)
        for k,name in enumerate(names):
            row[name]=float(quart[1,k])
            if detail:
                row[name+'_p25']=float(quart[0,k])
                row[name+'_p75']=float(quart[2,k])
                row[name+'_states']=int(np.isfinite(raw[:,k]).sum())
                row[name+'_cases']=int(np.isfinite(caseval[case_mask,k]).sum())
                row[name+'_cfg']=int(np.isfinite(cm[:,k]).sum())
        rows.append(row)
        for c,values in zip(cfgb[cmask]%ncfg,cm):
            sub=case_mask&(casecfg[cb%nc]==c)
            configrows.append(dict(config=str(config[c]),lo_deg=int(lo),hi_deg=int(hi),
                n_states=int(np.sum(has & (casecfg[idx]==c))),n_cases=int(sub.sum()),n_cfg=1,
                **dict(zip(names,map(float,values)))))
    return rows,configrows


def time_rms(x,cs):
    # Reconstruct moments from dimensionless coefficients at OR dynamic pressure.
    # Midpoints bound each native record's duration. No state propagation.
    i=x['case_idx']
    dt=x['weight_s']
    qsd=x['q_pa']*(np.pi/4)*x['diameter_m']**3
    diff={'ref_static':x['or_cm_static'], 'ref_damp':x['or_damp'],
          'app_aero':x['app_damp_aero'],'app_total':x['app_damp_total'],
          'damp_gap':x['app_damp_total']-x['or_damp'],
          'aero_gap':x['app_damp_aero']-x['or_damp'], 'jet':x['app_damp_jet'],
          'fin_gap':x['app_fin_cm']-x['or_fin_cm'], 'body_gap':x['cross_body_cm']-x['or_body_cm'],
          'side_gap':x['cross_lift_cm']-x['or_lift_cm'],
          'nose_gap':x['base_body_cm']-x['or_nose_potential_cm'],'log_noise':x['or_cm_log_resid']}
    for k in ('base','cross'):
        diff[k+'_static_gap']=x[k+'_cm_static']-x['or_cm_static']
        diff[k+'_net_gap']=x[k+'_cm_net']-x['or_cm_log']
        diff[k+'_log_static_gap']=x[k+'_cm_static']-x['or_cm_log_plus_damp']
    def rms(v,mask=1.):
        w=dt*mask
        return 1000*np.sqrt(np.bincount(i,w*(v*qsd)**2)/np.bincount(i,w))
    require(np.allclose(np.bincount(i,dt),WINDOW,atol=1.e-10,rtol=0), 'time weights')
    ans={k:rms(v) for k,v in diff.items()}
    for name,mask in [('resolved', x['transverse_m_s']>=.001), ('powered',x['powered']==1)]:
        for k in ['cross_static_gap','damp_gap']:
            ans[name+'_'+k]=rms(diff[k],mask)
    ans['ratio_aero_or']=ans['app_aero']/ans['ref_damp']
    ans['ratio_gap_static']=ans['damp_gap']/ans['cross_static_gap']
    cases=[{**c,**{k:float(v[j]) for k,v in ans.items()}} for j,c in enumerate(cs)]
    proxy=np.array([c['exit_proxy_deg'] for c in cs])
    groups=[]
    for lo,hi in zip(EXIT_BINS,EXIT_BINS[1:]):
        sel=(proxy>=lo)&(proxy<hi)
        row=dict(exit_lo_deg=int(lo),exit_hi_deg=int(hi),n_cases=int(sel.sum()),
                 n_cfg=len({c['config'] for c,b in zip(cs,sel) if b}))
        for test in ('','resolved_','powered_'):
            row[test+'damp_over_static']=int((ans[test+'damp_gap'][sel]>ans[test+'cross_static_gap'][sel]).sum())
        row['damp_over_logged']=int((ans['damp_gap'][sel]>ans['cross_log_static_gap'][sel]).sum())
        row['fin_over_body']=int((ans['fin_gap'][sel]>ans['body_gap'][sel]).sum())
        row['aero_over_ref']=int((ans['app_aero'][sel]>ans['ref_damp'][sel]).sum())
        row['net_smaller']=int((ans['cross_net_gap'][sel]<ans['base_net_gap'][sel]).sum())
        for k,v in ans.items():
            row[k]=float(np.median(v[sel]))
        groups.append(row)
    return groups,cases


def checks(x,cs):
    a=x['alpha_deg']
    i=x['case_idx']
    lo,hi=a<=20,a>20
    s=x['or_cm_static']
    naive=x['or_cn']*(x['or_cp_log_m']-x['or_cg_m'])/x['diameter_m']
    cpmask=hi&(abs(s)>=CM_MIN)&(abs(naive)>=CM_MIN)
    cflip=cpmask&(s*naive<0)
    gate=x['or_lift_factor']<1
    sel=hi&(abs(s)>=CM_MIN)
    band=(a>=25)&(a<30)&(abs(s)>=CM_MIN)&(abs(x['cross_cm_static'])>=CM_MIN)
    opp=band&(s*x['cross_cm_static']<0)
    check=dict(n_25_30_mask=int(band.sum()),n_opposite_25_30=int(opp.sum()),opposite_cases=len(np.unique(i[opp])),
               n=len(a), cases=len(cs),first_ms=1000*min(r['first_s'] for r in cs),
               min_angle=float(a.min()),max_angle=float(a.max()),min_mach=float(x['mach'].min()),
               max_mach=float(x['mach'].max()),n_under2=int((a<2).sum()),n_over20=int(hi.sum()),
               n_over20_cases=len(np.unique(i[hi])),n_cp_mask=int(cpmask.sum()),n_flip_cp=int(cflip.sum()),
               flip_cp_cases=len(np.unique(i[cflip])), n_small_transverse=int(sum(x['transverse_m_s']<.001)),
               n_flip_cross=int((sel&(s*x['cross_cm_static']<0)).sum()),n_cm_mask=int(sel.sum()),
               n_gate=int(gate.sum()),n_gate_cases=len(np.unique(i[gate])),n_over45=int(sum(a>45)),
               lift_range=np.percentile(x['cross_lift_cn'][gate]/x['or_lift_cn'][gate],[0,50,100]).tolist(),
               peak_cp_err_low=float(abs(x['or_cp_closure'][lo]).max()),
               peak_cp_err_high=float(abs(x['or_cp_closure'][hi]).max()),
               fin_larger=int(sum(c['fin_gap']>c['body_gap'] for c in cs)),
               gate_mach_range=[float(x['mach'][gate].min()),float(x['mach'][gate].max())])
    for k in ('side_scale_pct','side_x_diff_mm','fin_x_diff_mm','cn_check','cp_check_m','cm_check',
              'cg_diff_mm','body_cm_check','body_cn_check','max_alpha_diff_deg','max_speed_diff_m_s'):
        check[k if k.startswith('max_') else 'max_'+k]=max(abs(r[k]) for r in cs)
    check['rate_bad']=sum(c['rate_sign_bad'] for c in cs)
    return check


def read_results(tmp):
    info=json.loads((tmp/'verified.json').read_text())
    require(sha(tmp/'all.npz')==info['data_sha256'] and sha(tmp/'cases.json')==info['cases_sha256'],'cache hashes')
    for f,h in info['sources'].items():
        require(sha(HERE.parent/f)==h,'source changed',f)
    cs=json.loads((tmp/'cases.json').read_text())
    with np.load(tmp/'all.npz') as arr:
        x=dict(arr)
    return x,cs,info


def subset(rows,names):
    return [{k:row[k] for k in names} for row in rows]


def summary(tmp,out):
    x,cs,info=read_results(tmp)
    vals=metrics(x)
    broad,config=aggregate(x,cs,vals,BINS,True)
    fine,byconfig=aggregate(x,cs,vals,np.arange(51),True)
    groups,cases=time_rms(x,cs)
    info['checks']=checks(x,cases)
    out.mkdir(exist_ok=True,parents=True)
    cols=list(broad[0])[:5]+list(vals)
    csvfile(out/'瞬时攻角分箱.csv',tidy(subset(broad,cols)))
    csvfile(out/'离轨攻角分组_RMS.csv',groups)
    csvfile(out/'逐工况_RMS与校验.csv',cases)
    csvfile(out/'分构型逐度.csv',tidy(byconfig))
    csvfile(out/'逐度统计与样本数.csv',tidy(fine))
    csvfile(out/'分箱统计与样本数.csv',tidy(broad))
    (out/'audit.json').write_text(json.dumps(info,ensure_ascii=False,indent=2))
    payload=dict(checks=info['checks'],broad=subset(broad,cols),fine=fine,byconfig=byconfig,groups=groups)
    return payload,x,cs


def tidy(o):
    if isinstance(o,dict):
        return {k:tidy(v) for k,v in o.items()}
    if isinstance(o,list):
        return [tidy(v) for v in o]
    if isinstance(o,float) and not np.isfinite(o):
        return None
    return o


def render(payload,out):
    # The prose is specific to the archived 200-case study. Fail before publishing
    # if the dataset or reported headline numbers have changed.
    audit=payload['checks']
    row=payload['groups'][0]
    require([audit[k] for k in ['n','cases','n_flip_cp','n_cp_mask','n_gate','n_gate_cases','n_25_30_mask',
            'n_opposite_25_30','opposite_cases','fin_larger','rate_bad']]==
            [150313,200,1490,3485,66,8,953,392,33,200,0], 'revisit narrative')
    require(row['n_cases']==row['damp_over_static']==row['resolved_damp_over_static']==row['powered_damp_over_static']==57,
            'unexpected RMS summary')
    require([round(row[k],3) for k in ['cross_static_gap','damp_gap','jet']]==[.195,6.284,.249], 'RMS summary')
    require(row['net_smaller']==50 and round(row['ratio_aero_or'],2)==5.13, 'damping narrative')
    page=(HERE/'rail_coefficients.html').read_text()
    data=json.dumps(tidy(payload),ensure_ascii=False,separators=(',',':'),allow_nan=False)
    (out/'同状态系数对照.html').write_text(page.replace('__PAYLOAD__',data))


def export_samples(x,cs,out):
    keys=[k for k in x if k!='case_idx']
    ids=[c['id'] for c in cs]
    with gzip.open(out/'逐时刻系数.csv.gz','wt',encoding='utf-8-sig',newline='',compresslevel=4) as f:
        w=csv.writer(f,lineterminator='\n')
        w.writerow(['id',*keys])
        for i,*values in zip(x['case_idx'],*(x[k] for k in keys)):
            w.writerow([ids[i],*['' if not np.isfinite(v) else format(v,'.16g') for v in values]])


def package(out):
    files=[*sorted(out.glob('*.csv')),out/'audit.json',out/'同状态系数对照.html',out/'逐时刻系数.csv.gz']
    for extra in ('系数比值曲线.png','说明.md'):
        if (out/extra).exists():
            files.append(out/extra)
    src=[HERE/p for p in ('RailStaticCoefficients.java','rail_coefficients.py','rail_coefficient_report.py',
                          'rail_coefficients.html')]
    test=HERE.parent/'tests'/'test_rail_coefficients.py'
    if test.exists():src.append(test)
    with zipfile.ZipFile(out.parent/'同状态系数对照_数据与代码.zip','w',zipfile.ZIP_DEFLATED,compresslevel=5) as f:
        for path in files:
            f.write(path,path.name,compress_type=zipfile.ZIP_STORED if path.suffix in ['.gz','.png'] else zipfile.ZIP_DEFLATED)
        for path in src:
            f.write(path,str(path.relative_to(HERE.parent)))
        f.writestr('SHA256.txt',''.join(sha(path)+'  '+str(path.name if path in files else path.relative_to(HERE.parent))+'\n'
                                        for path in files+src))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work',required=True,type=Path)
    parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--samples',action='store_true')
    parser.add_argument('--package',action='store_true')
    opt=parser.parse_args()
    payload,x,cs=summary(opt.work,opt.out)
    render(payload,opt.out)
    print('Offline report ready',flush=True)
    if opt.samples:
        export_samples(x,cs,opt.out)
    if opt.package:
        package(opt.out)


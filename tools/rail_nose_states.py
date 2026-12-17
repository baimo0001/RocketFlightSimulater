"""Compare 1110 and 1111 on the exact same saved OR and APP states; no trajectories."""
import csv, gzip, json, os
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
import numpy as np
from rocket.models import build_models
from rocket.motor import build_motor
from tools.rail_coefficients import csvfile, require, sha, CN_MIN, safe_ratio
from tools.rail_complement_summary import read
from tools.rail_full_compare import compare, summarize, BINS
from tools.rail_full_tables import group_table
from tools.rail_factorial import pitch_damp
from tools.rail_nose import variant

METRICS=('delta_cn','delta_cm','delta_cp_cal','delta_damp','m_static_mNm','m_damp_mNm',
         'nose_dcm','side_dcm','fin_dcm','nose_dcn','side_dcn','fin_dcn','delta_ca')
POINTS=('t_s','from_exit_s','from_peak_s','alpha_deg','mach','q_pa','cg_m',
        'cn_or','cm_or','cp_or_m','cn_1110','cm_1110','cp_1110_m','cn_1111','cm_1111','cp_1111_m',
        'damp_or','damp_1111','delta_cn','delta_cm','delta_cp_cal','delta_damp','delta_ca',
        'nose_dcm','side_dcm','fin_dcm','m_static_mNm','m_damp_mNm','m_1110_mNm','pitch_rate',
        'early','near','coast','gate')

def four(m,ex,work):
    k=m['id']
    data,a,n=compare(m,ex,work)
    p=json.loads((ex/'archive/inputs'/(k+'_cross.json')).read_text())
    ratio=float(m['ratio'])
    fd=variant('1111',ratio)(p,build_motor(p),{},build_models(p),(0.,0.,1.),{})
    ang=np.radians(data['alpha_deg'])
    g=data['cg_m']
    d=fd.diam
    def evaluate(alpha,mach,cg):
        # Constant matched drag has no Reynolds or thrust dependence.
        co=fd.aero.coeffs(mach,0.,alpha)
        ca,cn,arm=fd.angular.load(alpha,co.axial,cg)
        return ca,cn,arm/d
    ca,cn,cm=np.array([evaluate(float(x),float(y),float(z)) for x,y,z in zip(ang,data['mach'],g)]).T
    (ng,arm),_=fd.aero.components
    delta=ng*np.sin(ang)*(1-np.cos(ang))
    shift=delta*(arm-g)/d
    a.update(n_only_cn_max=max(abs(cn-data['cn_111']-delta)),
             n_only_cm_max=max(abs(cm-data['cm_111']-shift)),
             n_only_ca_max=max(abs(ca-data['delta_ca']-p['body']['drag_coefficient'])),
             npz_sha=sha(work/(k+'.npz')),geometry_sha=sha(work/(k+'.parts.geometry')))
    require(max(a[s] for s in ('n_only_cn_max','n_only_cm_max','n_only_ca_max'))<1e-11,k,'isolation')
    with np.load(work/(k+'.npz')) as bundle:
        b=bundle['b']
    speed=b[:,2]*b[:,11]
    damp=np.full_like(cn,np.nan)
    damp[:n]=[pitch_damp(ratio,w,v,c,t) for w,v,c,t in zip(data['pitch_rate'][:n],speed,
                      (cm+cn*g/d)[:n],data['transverse_m_s'][:n])]
    cp=g+d*safe_ratio(cm,cn,CN_MIN)
    difcn=cn-data['cn_or']
    difcm=cm-data['cm_or']
    difd=damp-data['damp_or']
    mult=1000*data['q_pa']*fd.area*d
    nose=data['nose_dcm']+shift
    err=difcm-nose-data['side_dcm']-data['fin_dcm']
    data.update(cn_1110=data['cn_111'],cm_1110=data['cm_111'],cp_1110_m=data['cp_111_m'],
                m_1110_mNm=data['m_static_mNm'],cn_1111=cn,cm_1111=cm,cp_1111_m=cp,damp_1111=damp,
                delta_cn=difcn,delta_cm=difcm,delta_cp_cal=(cp-data['cp_or_m'])/d,delta_damp=difd,
                net_delta=difcm-difd,nose_dcn=data['nose_dcn']+delta,nose_dcm=nose,closure_dcm=err,
                m_static_mNm=mult*difcm,m_nose_mNm=mult*nose,m_other_mNm=mult*(difcm-nose),
                m_damp_mNm=mult*difd,m_net_mNm=mult*(difcm-difd),diameter_m=np.full_like(cn,d))
    a['or_damp_max_1110']=a.pop('or_damp_max')
    a.update(max_closure=max(abs(err)),or_damp_max_1111=max(abs(difd[:n])))
    return data,a,n

def stats(z,label,mask):
    r=dict(band=label,n=int(mask.sum()),cp_n=int(np.isfinite(z['delta_cp_cal'][mask]).sum()),
           alpha_min=float(z['alpha_deg'][mask].min()),alpha_max=float(z['alpha_deg'][mask].max()))
    for metric in METRICS:
        v=z[metric][mask]
        v=abs(v[np.isfinite(v)])
        for name,q in [('p50',50),('p95',95),('max',100)]:
            r[metric+'_'+name]=float(np.percentile(v,q)) if len(v) else ''
    return r

def work_case(job):
    m,ex,work,tmp,expected=job
    k=m['id']
    d,a,n=four(m,ex,work)
    require(a['or_parts_sha']==expected,k,'reference changed')
    windows=[]
    compressed={}
    with (tmp/(k+'.csv')).open('w') as f:
        for src,sl in [('OR',slice(0,n)),('APP',slice(n,None))]:
            windows+=summarize(m,d,sl,src)
            z={name:d[name][sl] for name in POINTS}
            cols=np.column_stack(list(z.values()))
            np.savetxt(f,cols,fmt=k+','+src+','+','.join(['%.12g']*len(z)))
            compressed[src]=np.array([d[name][sl] for name in ('alpha_deg','near','coast','gate','early','mach',*METRICS)])
    np.savez(tmp/(k+'.npz'),**compressed)
    return a,windows

def run(ex,work,previous,out,tmp):
    tmp.mkdir(exist_ok=True,parents=True)
    stamp=json.loads((previous/'清点.json').read_text())['files']
    require(sha(work/'sources.csv')==stamp['状态来源.csv'] and
            sha(previous/'同状态校验.csv')==stamp['同状态校验.csv'],'archive changed')
    rows=read(work/'sources.csv')
    expected={r['id']:r['or_parts_sha'] for r in read(previous/'同状态校验.csv')}
    require(len(rows)==len(expected)==200,'coverage')
    jobs=[(m,ex,work,tmp,expected[m['id']]) for m in rows]
    audit=[]; windows=[]
    with ProcessPoolExecutor(5) as pool:
        for a,w in pool.map(work_case,jobs):
            audit.append(a); windows.extend(w)
            if len(audit)%50==0:print(len(audit),flush=True)
    csvfile(out/'同状态校验.csv',audit)
    csvfile(out/'窗口逐组.csv',windows)
    csvfile(out/'窗口分组.csv',group_table(read(out/'窗口逐组.csv'),'window'))
    bands=[]
    for src in ('OR','APP'):
        arrays=[]
        for row in rows:
            with np.load(tmp/(row['id']+'.npz')) as z:arrays.append(z[src])
        join=np.concatenate(arrays,axis=1)
        data=dict(zip(('alpha_deg','near','coast','gate','early','mach',*METRICS),join))
        ang=data['alpha_deg']
        masks={'all':ang>=0,'early':data['early']>0,'near':data['near']>0,'low':data['mach']<.05,
               'coast_gate':(data['coast']>0)&(data['gate']>0),'over90':ang>90,
               'near_over90':(data['near']>0)&(ang>90)}
        masks.update({f'{lo:g}-{min(hi,180):g}':(ang>=lo)&(ang<hi) for lo,hi in zip(BINS,BINS[1:])})
        starts=np.cumsum([0]+[x.shape[1] for x in arrays])
        for key,sel in masks.items():
            if not sel.any():continue
            n=sum(sel[i:j].any() for i,j in zip(starts,starts[1:]))
            bands.append(dict(source=src,n_cases=n,**stats(data,key,sel)))
        require(sum(int(x['n']) for x in bands if x['source']==src and '-' in x['band'])==len(ang),src)
        print(src,len(ang),max(ang),flush=True)
    csvfile(out/'瞬时攻角与窗口逐点统计.csv',bands)
    with gzip.open(out/'同状态逐点.csv.gz','wb',compresslevel=1) as f:
        f.write(('id,source,'+','.join(POINTS)+'\n').encode('utf-8-sig'))
        for m in rows:
            f.write((tmp/(m['id']+'.csv')).read_bytes().replace(b',nan,',b',,').replace(b',nan,',b',,'))
    print('complete',len(audit),flush=True)

if __name__=='__main__':
    def env(k):return Path(os.environ[k]).resolve()
    run(env('EX'),env('TMPA')/'paired',env('NEW'),env('NOUT'),env('NR')/'states')


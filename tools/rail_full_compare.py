"""Compare stored DFM_111 and OpenRocket states with new static evaluations only."""
import argparse, csv, gzip, json, math
from pathlib import Path
import numpy as np
from tools.rail_coefficients import (input_projection,sha,require,csvfile,CN_MIN,HERE,safe_ratio,JAR_ID)
from tools.rail_complement_summary import read
from tools.rail_factorial import compatibility,pitch_damp
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.atmosphere import dynamic_viscosity

BINS=(0.,2.,5.,12.,20.,25.,30.,40.,45.,60.,80.,90.,100.,120.,140.,160.,180.000001)

def compare(m,ex,work):
    k=m['id']
    proj=ex/'archive/inputs'/(k+'_cross.json')
    require(m['project_sha']==sha(proj),k,'changed project')
    p=json.loads(proj.read_bytes())
    ratio=float(m['ratio'])
    fd=compatibility('111',ratio)(p,build_motor(p),{},build_models(p),(0.,0.,1.),{})
    d=fd.diam
    with np.load(work/(k+'.npz')) as src:
        a,b,app,times=[src[n] for n in ['a','b','app','times']]
    n=len(b)
    _,alpha,mach,pressure,cn,cd,net,_,cp,cg,temp,sound,*_,damp=b.T
    speed,kin_alpha,trans,rate=input_projection(a,fd.wind)
    machspeed=mach*sound
    qref=.5*pressure/(287.053*temp)*machspeed**2
    z=np.loadtxt(work/(k+'.parts'),delimiter=',',skiprows=1)
    t,refcn,refcp,tip,nose,nx,tube,tx,fin,fx=z.T
    require(np.array_equal(t[:n],b[:,0]) and np.array_equal(t[n:],app[:,0]),k,'time')
    require(np.isfinite(z).all(),k,'java output')
    # Java supplies static reference quantities. Reference log includes an additive Cm perturbation.
    g=np.r_[cg,[fd.mass.at(float(time)).cg_m for time in t[n:]]]
    q=np.r_[qref,app[:,11]]
    rcm=tip-refcn*g/d
    noise=net+damp-rcm[:n]
    cn_verify=max(abs(cn-refcn[:n]))
    cp_verify=max(abs(cp-refcp[:n]))
    require(cn_verify<1.e-7 and cp_verify<1e-6 and max(abs(noise))<.000501,k,cn_verify,cp_verify,max(abs(noise)))
    ang=np.r_[alpha,np.radians(app[:,7])]
    ma=np.r_[mach,app[:,8]]
    deg=np.degrees(ang)
    reynolds=(2*qref/machspeed)*p['body']['length_m']/np.array([dynamic_viscosity(float(x)) for x in temp])
    # Same coefficient and damping routines as the archived compatibility study.
    # The matched constant Cd is independent of Reynolds number and motor state.
    def evaluate(i):
        aa=float(ang[i])
        co=fd.aero.coeffs(float(ma[i]),float(reynolds[i]) if i<n else 0.,aa,powered=t[i]<float(m['burn_s']))
        ca,normal,arm=fd.angular.load(aa,co.axial,float(g[i]))
        pitch=arm/d
        value=pitch_damp(ratio,rate[i],machspeed[i],pitch+normal*g[i]/d,trans[i]) if i<n else np.nan
        return ca,normal,pitch,value,fd.angular.force
    ca,normal,cm,da,body=np.array([evaluate(i) for i in range(len(t))]).T
    req_cn=max(abs(normal[n:]-app[:,9]))
    req_cm=max(abs(cm[n:]-app[:,10]/(q[n:]*fd.area*d)))
    require(req_cn<1.e-8 and req_cm<1.e-8,k,'software reconstruction',req_cn,req_cm)
    # Split body load using the reference planform. Independently check against Java components.
    area,center,front=np.loadtxt(work/(k+'.parts.geometry'),delimiter=',')
    sin=np.sin(ang);cos=np.cos(ang)
    gate=(ma<.05)&(ang>math.pi/4.)
    low=(ma<.05)
    side=1.1*area/fd.area*np.where(gate,(ma/.05)**2,1.)*sin**2
    potential=2.*sin
    (ng,ng_x),(fg,fg_x)=fd.aero.components
    app_nose=ng*sin*cos
    app_side=body*sin**2
    app_fin=normal-app_side-app_nose
    pred_body=potential+side
    bodycheck=np.max(abs(pred_body-nose-tube))
    momentcheck=np.max(abs((potential*(front-g)+side*(center-g)-nose*(nx-g)-tube*(tx-g))/d))
    de_head=(app_nose*(ng_x-g)-potential*(front-g))/d
    de_cross=(app_side*(fd.angular.center-g)-side*(center-g))/d
    de_fin=(app_fin*(fg_x-g)-fin*(fx-g))/d
    cp_app=g+d*safe_ratio(cm,normal,CN_MIN)
    cp_or=g+d*safe_ratio(rcm,refcn,CN_MIN)
    gap_damp=da.copy()
    gap_damp[:n]-=damp
    mult=1000.*q*fd.area*d
    def extend(arr):
        return np.r_[arr,np.full(len(app),np.nan)]
    exit_t,burn,peak,deploy=times
    tau=t-np.r_[np.full(n,float(m['exit_s'])),np.full(len(app),exit_t)]
    tp=t-np.r_[np.full(n,float(m['peak_s'])),np.full(len(app),peak)]
    coast=t>=np.r_[np.full(n,float(m['burn_s'])),np.full(len(app),burn)]
    early=tau<=1.5+1.e-10
    late=(np.abs(tp)<=1.+1e-10)
    require(int(np.sum((gate&coast)[n:]))==int(m['gate_app_old']),k,'activation')
    require(int(sum(early[:n]))==int(m['early_records']),k,'coverage')
    # Dense reference intervals and individual event samples are never spliced with interpolation.
    w=np.r_[np.diff(np.r_[float(m['exit_s']),t[:n]]),np.diff(np.r_[times[0],t[n:]])]
    w[:n]=np.where(w[:n]>.00201,np.nan,w[:n])
    data=dict(t_s=t,from_exit_s=tau,from_peak_s=tp,alpha_deg=deg,mach=ma,q_pa=q,cg_m=g,
              cn_or=refcn,cn_111=normal,cm_or=rcm,cm_111=cm,cp_or_m=cp_or,cp_111_m=cp_app,
              damp_or=extend(damp),damp_111=da,log_cm=extend(net),noise=extend(noise),
              delta_cn=normal-refcn,delta_cm=cm-rcm,delta_cp_cal=(cp_app-cp_or)/d,delta_damp=gap_damp,
              net_delta=cm-rcm-gap_damp,delta_ca=ca-p['body']['drag_coefficient'],
              nose_dcn=app_nose-potential,side_dcn=app_side-side,fin_dcn=app_fin-fin,
              nose_dcm=de_head,side_dcm=de_cross,fin_dcm=de_fin,
              closure_dcm=cm-rcm-de_head-de_cross-de_fin,
              m_static_mNm=mult*(cm-rcm),m_damp_mNm=mult*gap_damp,m_net_mNm=mult*(cm-rcm-gap_damp),
              m_nose_mNm=mult*de_head,m_side_mNm=mult*de_cross,m_fin_mNm=mult*de_fin,
              m_other_mNm=mult*(cm-rcm-de_head),m_noise_mNm=mult*extend(noise),
              normal_delta_N=q*fd.area*(normal-refcn),transverse_m_s=extend(trans),pitch_rate=extend(rate),
              near=late,low=low,gate=gate,coast=coast,early=early,dt=w)
    audit=dict(id=k,or_source=m['or_source'],ref_states=n,app_states=len(app),
            or_low=int(sum(low[:n])),app_low=int(sum(low[n:])),or_near=int(sum(late[:n])),app_near=int(sum(late[n:])),
            or_gate_coast=int(sum((gate&coast)[:n])),app_gate_coast=int(sum((gate&coast)[n:])),
            or_cn_log_max=cn_verify,or_cp_log_m_max=cp_verify,or_cm_perturb_max=max(abs(noise)),
            or_alpha_check_deg=np.max(abs(np.degrees(kin_alpha-alpha))),or_speed_check_m_s=max(abs(machspeed-speed)),
            app_cn_log_max=req_cn,app_cm_log_max=req_cm,or_body_cn_check=bodycheck,or_body_cm_check=momentcheck,
            max_closure=max(abs(data['closure_dcm'])),or_alpha_max=deg[:n].max(),app_alpha_max=deg[n:].max(),
            or_damp_max=max(abs(gap_damp[:n])),min_air_m_s=min(machspeed),ref_min_perp_m_s=min(trans),
            trans_below=int(sum(trans<.001)),below_damp_nonzero=int(sum((trans<.001)&(abs(damp)>1.e-10))),
            zero_cm_rate_sign=int(sum((trans>=.001)&(rate*damp<0)&(abs(damp)>1.e-9))),
            body_center_mm=1000*(fd.angular.center-center),exit_gap_s=tau[0],
            or_max_weight=np.nanmax(w[:n]),or_parts_sha=sha(work/(k+'.parts')))
    return data,audit,n

def masks(data,sl,source):
    def s(k):return data[k][sl]
    tau=s('from_exit_s')
    z=np.ones(len(tau),dtype=bool)
    grp={'all':z,'half':tau<=.5000000001,'early':s('early'),'early_gt20':s('early')&(s('alpha_deg')>=20),
         'near':s('near'),'near_pre':s('near')&(s('from_peak_s')<=0),'near_post':s('near')&(s('from_peak_s')>0),
         'low':s('low'),'gate':s('gate'),'coast_gate':s('gate')&s('coast'),
         'apo_event':abs(s('from_peak_s'))<1.e-7,'burn':~s('coast'),
         'near_over90':s('near')&(s('alpha_deg')>=90)}
    if source=='OR':
        grp['trans_lt001']=s('transverse_m_s')<.001
    return grp

MEASURES=('delta_cn','delta_cm','delta_cp_cal','delta_damp','net_delta','delta_ca','nose_dcn','fin_dcn','side_dcn',
          'nose_dcm','fin_dcm','side_dcm','closure_dcm','m_static_mNm','m_damp_mNm','m_net_mNm','m_nose_mNm',
          'm_side_mNm','m_fin_mNm','m_other_mNm','m_noise_mNm','normal_delta_N')
def rms(x,w):
    return math.sqrt(np.average(x*x,weights=w))

def summarize(m,data,sl,source):
    full=source=='APP' or m['or_source']!='events'
    groups=masks(data,sl,source)
    result=[]
    for group,mask in groups.items():
        if not np.any(mask):continue
        row={k:m[k] for k in ('id','config','exit_deg','fail','tumble','or_source')}
        row.update(source=source,window=group,n=int(mask.sum()),max_alpha_deg=data['alpha_deg'][sl][mask].max())
        # Midpoint quadrature on dense states only. Match the legacy 1.5 s
        # calculation exactly. Never weight across an unsampled interval.
        use_weight=full or group in ('early','half','early_gt20','burn')
        t=data['t_s'][sl]
        wd=np.r_[np.diff(t)[0],np.diff(t)]
        w=(wd+np.r_[wd[1:],wd[-1]])*.5
        if not full:
            w[wd>.00201]=np.nan
        weights=w[mask]
        if group in ('early','half'):
            tau=data['from_exit_s'][sl][mask]
            span=1.5 if group=='early' else .5
            weights=np.diff(np.r_[0.,(tau[:-1]+tau[1:])/2.,span])
            require(np.all(weights>0.) and abs(sum(weights)-span)<1.e-10,m['id'],'weights')
        row['cp_n']=int(sum(np.isfinite(data['delta_cp_cal'][sl][mask])))
        row['noise_n']=int(sum(np.isfinite(data['noise'][sl][mask])))
        for col in MEASURES:
            vals=data[col][sl][mask]
            ok=np.isfinite(vals)
            y=vals[ok]
            ws=weights[ok]
            row[col+'_rms']=rms(y,ws) if len(y) and use_weight and np.isfinite(ws).all() else ''
            row[col+'_abs_max']=float(np.max(abs(y))) if len(y) else ''
        result.append(row)
    return result

def run(ex,work,out):
    sources=read(work/'sources.csv')
    records=[];audit=[]; bins=[]
    require(len(sources)==200,'grid size')
    with gzip.open(out/'同状态逐点.csv.gz','wt',encoding='utf-8-sig',newline='',compresslevel=2) as f:
        writer=csv.writer(f,lineterminator='\n')
        for i,m in enumerate(sources):
            d,a,n=compare(m,ex,work)
            audit.append(a)
            if i==0:writer.writerow(['id','source']+list(d))
            for src,sl in [('OR',slice(0,n)),('APP',slice(n,None))]:
                records+=summarize(m,d,sl,src)
                z={s:x[sl] for s,x in d.items()}
                def rows():
                    for vals in zip(*z.values()):
                        yield [m['id'],src]+[('' if np.isnan(x) else format(x,'.12g')) for x in vals]
                writer.writerows(rows())
                for lo,hi in zip(BINS,BINS[1:]):
                    g=(z['alpha_deg']>=lo)&(z['alpha_deg']<hi)
                    if g.any():
                        q=dict(id=m['id'],config=m['config'],source=src,lo=lo,hi=min(hi,180.),n=int(sum(g)),
                               early=int(sum(z['early']&g)),near=int(sum(z['near']&g)),gate=int(sum(z['gate']&g)))
                        q['cp_n']=int(sum(np.isfinite(z['delta_cp_cal'][g])))
                        for col in MEASURES:
                            w=z[col][g]
                            w=w[np.isfinite(w)]
                            q[col+'_median']=np.median(w) if len(w) else ''
                            q[col+'_rms']=np.mean(w*w)**.5 if len(w) else ''
                        bins.append(q)
            if (i+1)%25==0:print('compared',i+1,flush=True)
    csvfile(out/'状态来源.csv',sources)
    csvfile(out/'同状态校验.csv',audit)
    csvfile(out/'窗口逐组.csv',records)
    csvfile(out/'瞬时攻角逐组.csv',bins)
    print('done',len(records),len(bins))

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for k in ('ex','work','out'):p.add_argument('--'+k,type=Path,required=True)
    run(**vars(p.parse_args()))


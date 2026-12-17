"""Group by case first. Keep isolated event checks out of time-window statistics."""
import argparse
import json
from pathlib import Path
import numpy as np
from tools.rail_full_compare import MEASURES
from tools.rail_complement_summary import read
from tools.rail_coefficients import require, csvfile, sha, JAR_ID, HERE


def subgroups(r):
    yield 'all'
    if int(r['tumble']):
        yield 'tumble'
    else:
        yield 'no_tumble'
        yield ('fail' if int(r['fail']) else 'pass')+'_no_tumble'
    a=float(r['exit_deg'])
    for key,lo,hi in [('lt12',0,12),('lt20',0,20),('20to25',20,25),('ge25',25,100),('ge40',40,100)]:
        if lo<=a<hi:yield key

def group_table(rows,by):
    groups={}
    for r in rows:
        if by=='window' and not r['delta_cn_rms']:continue
        for g in subgroups(r) if by=='window' else ('all',):
            key=(r['source'],g,r[by])
            groups.setdefault(key,[]).append(r)
    for (src,band,level),z in groups.items():
        res=dict(source=src,group=band,**{by:level},n_cases=len(z),n_config=len(set(r['config'] for r in z)),
                 n_points=sum(int(r['n']) for r in z),n_cp=sum(int(r['cp_n']) for r in z))
        if by=='lo':res['hi']=z[0]['hi']
        else:
            residual=[float(r['m_other_mNm_rms'])/float(r['m_static_mNm_rms']) for r in z if float(r['m_static_mNm_rms'])>1e-15]
            res['other_over_static_median']=np.median(residual) if residual else ''
            res['nose_gt_other']=sum(float(r['m_nose_mNm_rms'])>float(r['m_other_mNm_rms']) for r in z)
        for m in MEASURES:
            ks=('_rms','_median') if by=='lo' else ('_rms','_abs_max')
            for suffix in ks:
                vals=[float(r[m+suffix]) for r in z if r[m+suffix]!='']
                res[m+suffix+'_median']=np.median(vals) if vals else ''
                if suffix=='_rms':res[m+'_rms_p95']=np.percentile(vals,95) if vals else ''
        yield res

def imu(path,out):
    import hashlib,csv
    from datetime import datetime
    rows=[]
    for i in range(5):
        f=path/('hedy_imu.csv' if not i else 'hermes%d.csv'%i)
        b=f.read_bytes()
        digest=hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
        if i:
            base='https://github.com/Filpass/Hermes-Rocket-Project/blob/75987c8a2bf91ff606dc28a4e46e2863ae0a8cee/data/Flight%d.csv'%i
            with f.open(encoding='utf-8-sig') as handle:
                r=list(csv.DictReader(handle,delimiter=',' if i==1 else ';'))
            t=np.array([datetime.fromisoformat(x['Timestamp']).timestamp() if i==1 else float(x['Time (s)']) for x in r])
            g=np.array([[float(x['Gyro_'+s+' (°/s)']) for s in 'XYZ'] for x in r])
        else:
            base='https://github.com/RocketPy-Team/RocketPy/blob/master/data/rockets/hedy/cats_tust/imu.csv'
            z=np.loadtxt(f,skiprows=1,delimiter=',',usecols=(0,5,6,7))
            t,g=z[:,0],z[:,1:]
        dt=np.diff(t)
        require(min(dt)>0 and np.all(np.isfinite(g)),f,'time or channels')
        rows.append(dict(flight=('Hermes '+str(i) if i else 'Hedy'),url=base,git_blob_sha1=digest,sha256=sha(f),
            records=len(t),span_s=round(np.ptp(t),6),dt_median_s=round(np.median(dt),6),dt_max_s=round(max(dt),6),
            rate_equivalent_hz=round(1/np.median(dt),3),x_abs_max=max(abs(g[:,0])),y_abs_max=max(abs(g[:,1])),
            z_abs_max=max(abs(g[:,2])),gyro_units='CSV deg/s vs driver rad/s; unresolved' if i else 'not stated in IMU header',
            used_for_fit=0))
    csvfile(out/'实飞记录核对.csv',rows)

def summarize(out,work,old):
    cases=read(out/'窗口逐组.csv')
    agg=list(group_table(cases,'window'))
    csvfile(out/'窗口分组.csv',agg)
    b=list(group_table(read(out/'瞬时攻角逐组.csv'),'lo'))
    csvfile(out/'瞬时攻角分箱.csv',b)
    imu(work,out)
    mix=read(out/'阻尼等权分歧.csv')
    cells=[]
    for f,m in [('0','0'),('0','1'),('1','0'),('1','1')]:
        for label,lo,hi in [('lt12',0,12),('lt20',0,20),('20to25',20,25),('ge25',25,180),('all',0,180)]:
            g=[r for r in mix if (r['F'],r['M'])==(f,m) and lo<=float(r['alpha_exit_deg'])<hi]
            res=dict(F=f,M=m,group=label,n=len(g))
            for col in ['original_pct','reference_pct','mid_pct','half_gap_pp','sigma_form_m']:
                x=np.array([float(r[col]) for r in g])
                res.update({col+'_p'+str(p):np.percentile(x,p) for p in (5,50,95)})
                res[col+'_mean']=np.mean(x)
            cells.append(res)
    csvfile(out/'阻尼分歧分组.csv',cells)
    for x in agg:
        if x['group'] in ('fail_no_tumble','pass_no_tumble','lt12','all') and x['window'] in ('early','near','coast_gate','half'):
            print(x['source'],x['group'],x['window'],x['n_cases'],x['n_points'],x['nose_gt_other'],
                  *[round(x[n],7) if x[n]!='' else None for n in ['m_static_mNm_rms_median','m_other_mNm_rms_median',
                    'm_damp_mNm_rms_median','other_over_static_median','delta_cp_cal_rms_median']])
    audit=read(out/'同状态校验.csv')
    state=read(out/'状态来源.csv')
    info=dict(files={f.name:sha(f) for f in out.glob('*.csv*')},scripts={f.name:sha(f) for f in list(HERE.glob('rail_full*.py'))+[HERE/'RailStaticCoefficients.java',HERE/'rail_factorial.py']},
              prev_table_sha=sha(old/'全因子1600次.csv'),jar_sha=JAR_ID,
              early=sum(int(r['early_records']) for r in state),or_states=sum(int(a['ref_states']) for a in audit),
              app_states=sum(int(a['app_states']) for a in audit),or_near_dense=sum(int(a['or_near']) for a in audit if a['or_source']!='events'),
              dense=sum(a['or_source']!='events' for a in audit),
              matched=sum(int(a['app_gate_coast'])>0 for a in audit),new_flights=0)
    require(info['early']==150313 and info['matched']==104 and len(state)==len(audit)==200,'counts')
    (out/'清点.json').write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding='utf8')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('out','work','old'):parser.add_argument('--'+name,type=Path,required=True)
    summarize(**vars(parser.parse_args()))


"""Data screening only. No identification of modal damping from the public recordings."""
import csv,json
from datetime import datetime
import numpy as np
from scipy.spatial.transform import Rotation
from scipy.signal import periodogram
from tools.rail_nose_events import read,env,require,sha,csvfile

def increment(t,g,peak,half,axis,unit):
    # Integrate body-frame samples in chronological order. Distinguish axis change, rotation
    # angle, and total swept angular distance. Interpolate only at the two interval ends.
    lo,hi=peak-half,peak+half
    if lo<t[0] or hi>t[-1]:return None
    grid=np.r_[lo,t[(t>lo)&(t<hi)],hi]
    omega=np.stack([np.interp(grid,t,x) for x in g.T],axis=1)
    if unit=='deg/s':omega=np.radians(omega)
    increments=np.diff(grid)[:,None]*(omega[1:]+omega[:-1])/2
    r=Rotation.identity()
    for step in Rotation.from_rotvec(increments):r=r*step
    a=np.eye(3)[axis]
    ang=np.arccos(np.clip(a@r.apply(a),-1.,1.))
    return dict(half_window_s=half,unit=unit,raw_body_axis='XYZ'[axis],n_intervals=len(grid)-1,
                dt_max_s=max(np.diff(grid)),net_rotation_deg=np.degrees(r.magnitude()),
                axis_change_deg=np.degrees(ang),integral_speed_deg=np.degrees(np.linalg.norm(increments,axis=1).sum()),
                unit_test_independent_flip_available=0)

def run():
    base=env('TMPA')
    out=env('NOUT')
    meta=json.loads((env('NR')/'hedy_peak.json').read_text())
    q=read(env('NEW')/'实飞记录核对.csv')
    result=[];checks=[]
    for i,r in enumerate(q):
        path=base/('hermes%d.csv'%i if i else 'hedy_imu.csv')
        require(sha(path)==r['sha256'],path)
        if i:
            with path.open(encoding='utf-8-sig') as f:
                rows=list(csv.DictReader(f,delimiter=',' if i==1 else ';'))
            if i==1:
                ts=[datetime.fromisoformat(x['Timestamp']) for x in rows]
                t=np.array([(x-ts[0]).total_seconds() for x in ts])
            else:t=np.array([float(x['Time (s)']) for x in rows])
            g=np.array([[float(x['Gyro_'+c+' (°/s)']) for c in 'XYZ'] for x in rows])
            peak=t[np.argmax([float(x['Altitude (m)']) for x in rows])]
            axis=0
        else:
            t,x,y,z=np.loadtxt(path,skiprows=1,delimiter=',',usecols=[0,5,6,7]).T
            g=np.stack((x,y,z),axis=1)
            peak=float(meta['max_t_s'])
            axis=1
            rem=abs(14.28*g-np.rint(g*14.28))
            require(np.max(rem)<1e-9 and len(rem)==24564,'CATS export scale')
            ps=[]
            for start in np.arange(0.,12.):
                sel=(t>=start)&(t<start+2.)
                f,power=periodogram(g[sel,::2],fs=100.,axis=0,window='hann',detrend='linear')
                spectrum=np.sum(power,axis=1)
                idx=np.argsort(spectrum[1:])[::-1][:3]+1
                ps.append(dict(start_s=start,end_s=start+2,n=sum(sel),bin_hz=f[1],**{
                    f'peak{j+1}_hz':f[l] for j,l in enumerate(idx)},**{
                    f'peak{j+1}_psd':spectrum[l] for j,l in enumerate(idx)}))
            csvfile(out/'Hedy横向频谱检查.csv',ps)
        dt=np.diff(t)
        require(np.all(dt>0.) and len(t)==int(r['records']),path)
        for delta in [1,2,3]:
            for unit in ('deg/s','rad/s'):
                test=increment(t,g,peak,delta,axis,unit)
                if test is not None:result.append(dict(flight=r['flight'],peak_s=peak,**test))
        checks.append(dict(flight=r['flight'],url=r['url'],sha256=r['sha256'],records=len(t),peak_s=peak,
                      median_dt_s=np.median(dt),max_dt_s=max(dt),Tmin_median_s=8*np.median(dt),
                      Tmin_all_s=8*max(dt),fmax_median_Hz=1/(8*np.median(dt)),fmax_all_Hz=1/(8*max(dt)),
                      abs_gyro_max=abs(g).max(),cats_scale_max_resid='' if i else float(rem.max()),
                      samples_abs_any_ge_8_72=int(np.sum((abs(g)>=8.72).any(axis=1))) if i else '',
                      unit_evidence='label deg/s vs imu.gyro rad/s' if i else 'CATS dps and 14.28 quantization',
                      verified_period=0,used_for_fit=0))
    csvfile(out/'实飞采样检查.csv',checks)
    csvfile(out/'实飞顶点窗口积分.csv',result)
    (out/'Hedy顶点来源.json').write_text(json.dumps(meta,indent=2))
    print([np.round((r['half_window_s'],r['axis_change_deg'],r['net_rotation_deg'],r['integral_speed_deg']),3)
          for r in result if r['flight']=='Hedy' and r['unit']=='deg/s'])
if __name__=='__main__':run()


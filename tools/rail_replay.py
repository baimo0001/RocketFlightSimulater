"""Short translation replays using recorded attitude and normal load.
This tool cannot alter a product flight. It never extrapolates a replay to landing.
"""
import argparse
import json
import math
from pathlib import Path
import numpy as np
from scipy.integrate import solve_ivp
from scipy.interpolate import CubicSpline
from rocket.dynamics import FlightDynamics
from rocket.motor import build_motor
from rocket.models import build_models
from tools.rail_comparison import read_trace,ref_events
from tools.rail_phases import PILOTS,downwind
from tools.rail_study import STUDY,cases,stage_of
from tools.review_features import table


def normalize(vector):
    return vector/np.linalg.norm(vector,axis=-1,keepdims=True)


def inputs(e, path):
    p=e['project']
    d=FlightDynamics(p,build_motor(p),{},build_models(p),(0.,0.,1.),{})
    a=np.load(path/'app.npy')
    b=read_trace(path,'states.csv')
    c=read_trace(path,'rail.csv')
    t0=json.loads((path/'app-events.json').read_text())['rail_exit']
    ev=ref_events(path)
    t1=ev['LAUNCHROD']
    if not min(ev['RECOVERY_DEVICE_DEPLOYMENT']-t1,ev['APOGEE']-t1)>2.:
        raise ValueError('Not a complete two-second window')
    ia=(a[:,0]>=t0-1e-10)&(a[:,0]<t0+2.05)
    ib=(b[:,0]>=t1-1e-10)&(b[:,0]<t1+2.05)
    app=CubicSpline(a[ia,0]-t0,a[ia,1:10],extrapolate=False)
    ref=CubicSpline(b[ib,0]-t1,b[ib,1:10],extrapolate=False)
    wind=np.array(d.models.wind.velocity(0.,(0.,0.,0.)))
    # Recover ENU normal force from locally reported OR air state and CN.
    ic=(c[:,0]>t1)&(c[:,0]<t1+2.04)&np.isfinite(c[:,4])
    ra=c[ic]
    elapsed=ra[:,0]-t1
    yr=ref(elapsed)
    air=yr[:,3:6]-wind
    ar=normalize(yr[:,6:9])
    perp=air-ar*(ar*air).sum(axis=1,keepdims=True)
    q=.5*ra[:,3]/(287.053*ra[:,10])*(ra[:,2]*ra[:,11])**2
    fn=-normalize(perp)*(d.area*ra[:,4]*q)[:,None]
    if not np.isfinite(fn).all() or elapsed[0]>.002 or elapsed[-1]<=2.:
        raise ValueError('Missing OR normal load')
    force=CubicSpline(np.r_[0.,elapsed],np.vstack((fn[0],fn)),extrapolate=False)
    return d,t0,app,ref,force,wind,elapsed[0]


def translation(e,path):
    d,t0,app,ref,force,wind,lead=inputs(e,path)
    along=downwind(e['project']['wind']['direction_deg'])
    times=np.arange(201)/100.
    rows=[]
    for variant in ('baseline','self','axis','normal','axis_normal','axis_normal_air'):
        use_axis=variant.startswith('axis')
        use_normal='normal' in variant
        use_air=variant.endswith('air')
        def rhs(t,state):
            axis=normalize((ref if use_axis else app)(t)[6:9])
            velocity=ref(t)[3:6] if use_air else state[3:6]
            # The transverse and axial loads see the substituted velocity.
            # Kinematics always use the integrated translation velocity.
            y=(*state[:3],*velocity,*axis,0.,0.,0.)
            info=d.evaluate(t0+t,y,False,True)
            acc=np.array(info['derivative'][3:6])
            if use_normal:
                u=velocity-wind
                lateral=u-axis*(u@axis)
                ours=-lateral*info['normal_force_n']/max(np.linalg.norm(lateral),1.e-12)
                acc+=(force(t)-ours)/info['mass'].mass_kg
            return (*state[3:6],*acc)
        if variant=='baseline':
            states=app(times)[:,:6]
        else:
            s=solve_ivp(rhs,(0.,2.),app(0.)[:6],t_eval=times,rtol=1.e-8,atol=1.e-10,
                        max_step=.005,method='RK45')
            if not s.success: raise ValueError(s.message)
            states=s.y.T
        error=states-ref(times)[:,:6]
        if variant=='self' and np.max(abs(states-app(times)[:,:6]))>.01:
            raise ValueError(('Self replay drift',e['id'],np.max(abs(states-app(times)[:,:6]))))
        for i,t in enumerate(times):
            rows.append(dict(id=e['id'],variant=variant,t_s=t,along_m=error[i,:2]@along,
                             dv_along_m_s=error[i,3:5]@along,altitude_m=error[i,2],
                             dv_up_m_s=error[i,5],self_position_delta_m=np.linalg.norm(states[i,:3]-app(t)[:3]),
                             or_first_force_offset_s=lead))
    return rows


def descent(e,path):
    """Only the app's post-deployment equations, from the actual OR deployment step."""
    p=e['project']
    along=downwind(p['wind']['direction_deg'])
    w=p['wind']['speed_m_s']
    if p['wind']['gust_enabled'] or p['recovery']['main']['enabled']:
        raise ValueError('This isolated comparison requires constant wind and single deployment')
    ref=read_trace(path,'deployment-states.csv')[0]
    landing=read_trace(path,'states.csv')[-1]
    app=np.load(path/'app.npy')
    t=json.loads((path/'app-events.json').read_text())['deployment']
    original=app[np.argmin(abs(app[:,0]-t))]
    def fall(x):
        d=FlightDynamics(p,build_motor(p),{},build_models(p),(0.,0.,1.),{'primary':x[0]})
        def hit(t,y): return y[2]
        hit.terminal=True
        hit.direction=-1
        def rhs(t,y): return d.evaluate(t,(*y,*x[7:10],0.,0.,0.),False)[:6]
        sol=solve_ivp(rhs,(x[0],x[0]+180.),x[1:7],events=hit,rtol=1.e-9,atol=1.e-11,max_step=.04)
        if not sol.success or not len(sol.t_events[0]): raise ValueError('No landing')
        return (sol.y[:2,-1]-x[1:3])@along,sol.t[-1]-x[0]
    drift,duration=fall(ref)
    compare,dt=fall(original)
    self_error=compare-(app[-1,1:3]-original[1:3])@along
    if abs(self_error)>.01: raise ValueError(('Descent self check',self_error))
    ref_dx=(landing[1:3]-ref[1:3])@along
    ref_dt=landing[0]-ref[0]
    return dict(id=e['id'],or_deploy_s=ref[0],or_descent_s=ref_dt,app_descent_s=duration,
                or_drift_m=ref_dx,app_drift_m=drift,delta_m=drift-ref_dx,
                wind_duration_m=w*(duration-ref_dt),relative_motion_m=drift-ref_dx-w*(duration-ref_dt),
                app_self_error_m=self_error,app_self_duration_error_s=dt-(app[-1,0]-original[0]))


def run(folder,root=STUDY):
    short,canopy=[],[]
    for e in cases('grid'):
        if e['id'] not in PILOTS and not (e['kind']=='main' and e['id'].endswith('_04_8')):
            continue
        path=folder/stage_of(e)/e['id']
        short.extend(translation(e,path))
        canopy.append(descent(e,path))
        print(e['id'],[round(x['along_m'],4) for x in short if x['id']==e['id'] and x['t_s']==2.],
              canopy[-1]['delta_m'],flush=True)
    table(root/'replay.csv',short)
    table(root/'descent.csv',canopy)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--folder',type=Path,required=True)
    run(**vars(parser.parse_args()))

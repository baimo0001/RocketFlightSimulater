"""One segmented ENU translation/axis kernel for single flight and dispersion."""
import bisect
import math
import threading
from enum import Enum
from contextlib import nullcontext
import numpy as np
from scipy.integrate import solve_ivp
from scipy.optimize import brentq, minimize_scalar
from .models import build_models
from .recovery import RecoverySystem
from .project import ProjectError, without_source_fields
from .dynamics import FlightDynamics, unit
from .diagnostic_features import exposure_integrals
from .dense import batch_dense,sample_states

_LSODA_LOCK=threading.RLock()  # ODEPACK's Fortran state is not reentrant across GUI threads.


def _refine_step(requested, limit, retries):
    """Keep the physical bound unchanged and ensure every rejected solve progresses."""
    # LSODA can return a step just over max_step. Repeating the same
    # initial-value problem with the same cap reproduces that overshoot.
    if retries >= 16:
        raise ProjectError('姿态积分步长多次收紧后仍超限，计算已停止。')
    new_step = limit if limit < requested else requested * .5
    if not 0. < new_step < requested:
        raise ProjectError('姿态积分步长无法继续收紧，计算已停止。')
    return new_step


class FlightStatus(str, Enum):
    NO_LIFTOFF = 'no_liftoff'
    FAILED_ASCENT = 'failed_ascent'
    NO_RAIL_EXIT = 'no_rail_exit'
    TRUNCATED = 'truncated'
    MODEL_LIMIT = 'model_limit'
    RAIL_EXIT = 'rail_exit'
    APOGEE = 'apogee'
    LANDED = 'landed'


def integrate_flight(project,motor,environment=None,cancel=None,models=None,
                     retain_samples=True,ascent_only=False,initial_state=None,stop_at_rail_exit=False,observation_times=None):
    p=without_source_fields(project);env=environment or {};launch=p['launch'];q=p['solver']
    physics=p['attitude']['physics']
    if physics=='legacy16':
        if observation_times is not None:
            raise ProjectError('1.6 模型只提供原版飞行结果，稠密观测拟合需切换到标准模型。')
        from .legacy16.kernel import integrate_flight as original
        result=original(p,motor,env,cancel,models,retain_samples,ascent_only,initial_state,stop_at_rail_exit)
        result['physics']=physics
        result['warnings'].insert(0,'1.6 模型仅供旧项目复现，保留旧事件处理及其局限。')
        return result
    if physics=='openrocket23' and p['attitude']['mode']!='B':
        raise ProjectError('OpenRocket 兼容模式需选择 B 档')
    custom=models is not None or initial_state is not None
    models=models or build_models(p,env)
    tilt,az=math.radians(launch['rail_tilt_deg']),math.radians(launch['rail_azimuth_deg'])
    rail=(math.sin(tilt)*math.sin(az),math.sin(tilt)*math.cos(az),math.cos(tilt))
    if 'tilt_east_deg' in env or 'tilt_north_deg' in env:
        rail=unit(math.tan(math.radians(env.get('tilt_east_deg',0.))),math.tan(math.radians(env.get('tilt_north_deg',0.))),1.)
    state=np.array([0.]*6+list(rail)+[0.]*3);rail_exited=initial_state is not None
    if initial_state is not None:state[:len(initial_state)]=initial_state
    deployments={};events=[];segments=[];phases=[];warnings=[];rail_diagnostics={};deployment_diagnostics={}
    dynamics=FlightDynamics(p,motor,env,models,rail,deployments)
    from .accelerator import bind
    fast=bind(dynamics,custom)
    start=dynamics.evaluate(0.,state,True,True)
    minimum_margin=(start['coefficients'].cp_m-start['mass'].cg_m)/p['body']['diameter_m']
    chutes=models.recovery.chutes if hasattr(models.recovery,'chutes') else RecoverySystem(p['recovery']).chutes
    diameter=p['body']['diameter_m']
    def margin(d):
        return (d['coefficients'].cp_m-d['mass'].cg_m)/diameter
    phase_metrics={}
    sm_points={'burnout_static_margin_cal':None,'max_q_static_margin_cal':None}
    def check_cancel():
        if cancel is not None and cancel.is_set():raise ProjectError('计算已取消')
    def event(name,time,value):
        events.append(dict(event=name,time_s=float(time),altitude_m=max(0.,float(value[2])),
            velocity_m_s=float(value[5]),speed_m_s=math.sqrt(sum(float(v)**2 for v in value[3:6]))))
        if name=='burnout':
            sm_points['burnout_static_margin_cal']=margin(dynamics.evaluate(time,value,not rail_exited,True))
        if name=='rail_exit':
            # Evaluate before releasing the guide: A must not erase exit AoA.
            detail=dynamics.evaluate(time,value,True,True)
            wind=models.wind.velocity(time,tuple(map(float,value[:3])))
            wind_speed=math.sqrt(sum(float(v)**2 for v in wind))
            ground_speed=events[-1]['speed_m_s']
            rail_diagnostics.update(rail_exit_alpha_deg=math.degrees(detail['alpha']),
                rail_exit_static_margin_cal=(detail['coefficients'].cp_m-detail['mass'].cg_m)/p['body']['diameter_m'],
                rail_exit_wind_speed_m_s=wind_speed,
                rail_exit_wind_speed_ratio=wind_speed/ground_speed if ground_speed>1e-9 else None)
        if name in ('deployment','main_deployment'):
            detail=dynamics.evaluate(time,value,False,True)
            prefix='deployment' if name=='deployment' else 'main_deployment'
            horizontal=math.hypot(float(value[3]),float(value[4]))
            deployment_diagnostics.update({prefix+'_speed_m_s':events[-1]['speed_m_s'],
                prefix+'_airspeed_m_s':detail['speed'],
                prefix+'_flight_path_angle_deg':(math.degrees(math.atan2(float(value[5]),horizontal))
                    if events[-1]['speed_m_s']>1e-9 else None),
                prefix+'_time_s':float(time)})
    event('ignition',0.,state);check_cancel()
    end=q['max_time_s'];knots=sorted(set(map(float,motor.time))|{motor.burnout_time})
    lift=0. if initial_state is not None else None
    if lift is None:
        def surplus(t):
            return dynamics.evaluate(t,state,True,True)['rail_acceleration']
        last=0.;last_force=surplus(0.)
        for node in sorted(set(knots+[.5*(a+b) for a,b in zip(knots[:-1],knots[1:])])):
            if node==0:continue
            force=surplus(node)
            if force>0:
                lift=brentq(surplus,last,node,xtol=1e-13) if last_force<=0 else last
                break
            last,last_force=node,force
    t=0.;apogee=None;landed=False;out_of_range=False;burnout_recorded=False
    peak_height=max(0.,float(state[2]));peak_speed=peak_mach=opening_load=max_alpha=0.;nfev=0
    alpha_time=alpha_q=None
    max_frequency=max_period_fraction=max_q=max_alpha_all=0.;minimum_damping=math.inf
    alpha_duration = impulse_proxy = alpha_duration_all = impulse_proxy_all = 0.
    over10=over20=exposure=0.
    # Arm only after the state crosses a positive displacement, not at a time seam.
    clearance=1e-6
    airborne=state[2]>clearance
    descending_start=airborne and state[5]<=0
    failed_ascent=False
    altitude_times={}
    # OpenRocket 23.09 identifies the peak after a 1 cm drop. Keep the true
    # peak in the output and expose a separate recovery trigger timestamp.
    detect_peak=physics=='openrocket23' and any(c.mode=='apogee' for c in chutes)
    recovery_peak=None
    peak_z=None
    def due(chute):
        return chute.scheduled_time(recovery_peak if detect_peak else apogee,motor.burnout_time,p['motor']['ejection_delay_s'],
                                    altitude_times.get(chute.name))
    if lift is None:
        status='no_liftoff';t=min(end,motor.duration);warnings.append('推力未克服重量，未起飞、未离轨。')
    elif lift>=end:status='truncated';t=end
    else:
        t=float(lift);event('liftoff',t,state)
        if not rail_exited and launch['rail_length_m']==0:
            rail_exited=True
            event('rail_exit',t,state)
        while t<end-1e-10 and not landed and not out_of_range and not (stop_at_rail_exit and rail_exited):
            check_cancel()
            if not burnout_recorded and t>=motor.burnout_time-1e-9:
                event('burnout',motor.burnout_time,state);burnout_recorded=True
            for chute in chutes:
                if chute.name in deployments:continue
                if (chute.mode=='altitude' and (apogee is not None or descending_start)
                        and state[2]<=chute.deploy_altitude_m+1e-8):
                    altitude_times.setdefault(chute.name,t)
                if chute.name=='main' and 'primary' not in deployments:continue
                if t>=due(chute)-1e-9:
                    if p['attitude']['mode']=='A':state[6:9]=dynamics.evaluate(t,state,not rail_exited,True)['axis']
                    deployments[chute.name]=t;state[9:12]=0.
                    event('deployment' if chute.name=='primary' else 'main_deployment',t,state)
            candidates=[end];i=bisect.bisect_right(knots,t+1e-9)
            if i<len(knots):candidates.append(knots[i])
            for chute in chutes:
                if chute.name in deployments:
                    finish=deployments[chute.name]+chute.inflation_time_s
                    if finish>t+1e-9:candidates.append(finish)
                elif chute.name=='primary' or 'primary' in deployments:
                    scheduled=due(chute)
                    if scheduled>t+1e-9:candidates.append(scheduled)
            target=min(candidates)
            inflating=any(at<=t<at+chute.inflation_time_s-1e-8 for chute in chutes for at in [deployments.get(chute.name,math.inf)])
            phase='rail' if not rail_exited else 'inflation' if inflating else 'descent' if deployments or apogee is not None and not chutes else 'delay' if apogee is not None else 'boost' if t<motor.burnout_time else 'coast'
            if not phases or phases[-1]['phase']!=phase:phases.append(dict(phase=phase,time_s=t))
            on_rail=not rail_exited;calls=0
            def rhs(ti,yi):
                nonlocal calls
                calls+=1
                if calls%64==0:check_cancel()
                if fast and not on_rail:return fast(ti,yi)
                return dynamics.evaluate(ti,yi,on_rail)
            functions=[];names=[]
            def add(name,function,direction):
                function.terminal=True;function.direction=direction;functions.append(function);names.append(name)
            if airborne:
                add('landing',lambda ti,yi:yi[2],-1)
            else:
                add('clearance',lambda ti,yi:yi[2]-clearance,1)
                add('failed_ascent',lambda ti,yi:yi[2]+clearance,-1)
            add('model_limit',lambda ti,yi:20000-launch['altitude_m']-yi[2],-1)
            if on_rail:add('rail_exit',lambda ti,yi:yi[0]*rail[0]+yi[1]*rail[1]+yi[2]*rail[2]-launch['rail_length_m'],1)
            if detect_peak and peak_z is not None and recovery_peak is None and peak_z>.01:
                add('recovery_trigger',lambda ti,yi:yi[2]-(peak_z-.01),-1)
            if airborne and not descending_start and apogee is None:
                add('apogee',lambda ti,yi:yi[5],-1)
            for chute in chutes:
                if (chute.name not in deployments and chute.mode=='altitude' and chute.name not in altitude_times and (apogee is not None or descending_start) and state[2]>chute.deploy_altitude_m):
                    add('altitude_'+chute.name,lambda ti,yi,height=chute.deploy_altitude_m:yi[2]-height,-1)
            step=q['max_step_s']
            if p['attitude']['mode']=='B' and not deployments and not on_rail:step=min(step,p['attitude']['max_step_s'])
            rotational=p['attitude']['mode']=='B' and not deployments and not on_rail
            if rotational and max_frequency>0:step=min(step,.99*math.pi/(10*max_frequency))
            rtol,atol=q['rtol'],q['atol']
            # A ballistic descent still integrates angular motion. With the
            # compatibility loads, LSODA's default local error budget can
            # accumulate millimetre-scale lateral drift after the apex.
            if (physics=='openrocket23' and phase=='descent' and rotational
                    and not chutes and q['method']=='LSODA'):
                rtol,atol=min(rtol,1e-10),min(atol,1e-12)
            retries=0
            while True:
                if (physics=='openrocket23' and phase=='descent' and not on_rail
                        and len(deployments)==len(chutes)>0 and t>=motor.duration
                        and state[5]<=0 and not custom):
                    from .recovery23 import descent
                    sol=descent(rhs,t,target,state,names,check_cancel)
                else:
                    with _LSODA_LOCK if q['method']=='LSODA' else nullcontext():
                        sol=solve_ivp(rhs,(t,target),state,method=q['method'],dense_output=True,events=functions,max_step=step,rtol=rtol,atol=atol)
                nfev+=sol.nfev;check_cancel()
                if not sol.success:raise ProjectError('飞行积分未收敛：'+sol.message)
                if fast and q['method']=='RK45':sol.sol=batch_dense(sol.sol)
                times=np.unique(np.r_[sol.t,(sol.t[:-1]+sol.t[1:])/2]);values=sol.sol(times)
                if fast and not on_rail:
                    details=[fast(float(ti),value,True) for ti,value in zip(times,values.T)]
                else:
                    details=[dynamics.evaluate(float(ti),value,on_rail,True) for ti,value in zip(times,values.T)]
                frequency=max(max_frequency,max(d['natural_frequency'] for d in details)) if rotational else max_frequency
                if rotational and frequency>0 and max(np.diff(sol.t),default=0.)>.99*math.pi/(10*frequency)*(1+1e-10):
                    # Re-integrate this segment before accepting it if a new
                    # q maximum tightened T_n/20. No invalid step is retained.
                    check_cancel()
                    step=_refine_step(step,.99*math.pi/(10*frequency),retries)
                    retries+=1
                    continue
                max_frequency=frequency
                if rotational:max_period_fraction=max(max_period_fraction,max(np.diff(sol.t),default=0.)*frequency/(2*math.pi))
                break
            span_name='guide' if on_rail else 'recovery' if deployments else 'free'
            stats=phase_metrics.setdefault(span_name,dict(max_alpha_deg=None,minimum_static_margin_cal=None,
                                                           max_dynamic_pressure_pa=0.,duration_s=0.))
            stats['duration_s']+=float(times[-1]-times[0])
            peak_q=max(details,key=lambda d:d['q'])
            if peak_q['q']>max_q:
                max_q=peak_q['q']
                sm_points['max_q_static_margin_cal']=margin(peak_q)
            stats['max_dynamic_pressure_pa']=max(stats['max_dynamic_pressure_pa'],peak_q['q'])
            angles=[d['alpha'] for d in details]
            pressures=[d['q'] for d in details]
            margins=[margin(d) for d in details]
            stats['minimum_static_margin_cal']=min(min(margins),stats['minimum_static_margin_cal']
                                                   if stats['minimum_static_margin_cal'] is not None else math.inf)
            active_angles=[math.degrees(d['alpha']) for d in details if d['speed']>p['attitude']['freeze_speed_m_s']]
            if active_angles:stats['max_alpha_deg']=max(stats['max_alpha_deg'] or 0.,max(active_angles))
            duration, impulse = exposure_integrals(times, [d['alpha'] for d in details], [d['q'] for d in details])
            alpha_duration_all += duration
            impulse_proxy_all += impulse
            if not on_rail and not deployments:
                alpha_duration += duration
                impulse_proxy += impulse
                over10+=exposure_integrals(times,angles,pressures,math.radians(10.))[0]
                over20+=exposure_integrals(times,angles,pressures,math.radians(20.))[0]
                negative=np.maximum(0.,-np.array(margins))*pressures
                exposure+=float(np.sum(np.diff(times)*(negative[:-1]+negative[1:])*.5))
            max_alpha_all=max(max_alpha_all,max((math.degrees(d['alpha']) for d in details
                if d['speed']>p['attitude']['freeze_speed_m_s']),default=0.))
            if not deployments:
                minimum_margin=min(minimum_margin,min((d['coefficients'].cp_m-d['mass'].cg_m)/p['body']['diameter_m'] for d in details))
            if rotational:
                minimum_damping=min(minimum_damping,min((d['damping_ratio'] for d in details
                    if d['q']>1. and d['damping_ratio'] is not None),default=math.inf))
            peak_height=max(peak_height,float(np.max(values[2])))
            speeds=np.sqrt(np.sum(values[3:6]**2,axis=0));machs=np.array([d['mach'] for d in details])
            for metric,kind in ((speeds,'speed'),(machs,'mach')):
                best=float(np.max(metric));j=int(np.argmax(metric))
                if 0<j<len(times)-1:
                    def value_at(ti):
                        value=sol.sol(ti)
                        return math.sqrt(sum(float(v)**2 for v in value[3:6])) if kind=='speed' else dynamics.evaluate(ti,value,on_rail,True)['mach']
                    optimum=minimize_scalar(lambda ti:-value_at(ti),bounds=(times[j-1],times[j+1]),method='bounded',options={'xatol':1e-10});best=max(best,-float(optimum.fun))
                if kind=='speed':peak_speed=max(peak_speed,best)
                else:peak_mach=max(peak_mach,best)
            for ti,d in zip(times,details):
                if not on_rail and not (deployments and ti>=min(deployments.values())) and d['speed']>p['attitude']['freeze_speed_m_s']:
                    if alpha_time is None or d['alpha']>max_alpha:
                        max_alpha=d['alpha'];alpha_time=float(ti);alpha_q=d['q']
            for chute in chutes:
                at=deployments.get(chute.name,math.inf)
                if t<=at+chute.inflation_time_s and float(sol.t[-1])>=at:
                    opening_load=max(opening_load,max((chute.opening_coefficient*d['q']*d['cda'] for ti,d in zip(times,details) if at-1e-9<=ti<=at+chute.inflation_time_s+1e-9),default=0.))
            if retain_samples or observation_times is not None:segments.append((t,float(sol.t[-1]),sol.sol,on_rail))
            previous=t;t=float(sol.t[-1]);state=sol.y[:,-1].copy();state[6:9]=unit(*state[6:9])
            if p['attitude']['mode']=='A' and not deployments:state[6:9]=details[-1]['axis']
            state[9:12]-=np.dot(state[9:12],state[6:9])*state[6:9]
            triggered=next((names[i] for i,ts in enumerate(sol.t_events) if len(ts)),None)
            if triggered=='clearance':
                airborne=True
            elif triggered=='failed_ascent':
                failed_ascent=True
                break
            elif triggered and triggered.startswith('altitude_'):
                altitude_times[triggered[9:]]=t
            elif triggered:
                event(triggered,t,state)
                if triggered=='rail_exit':rail_exited=True
                elif triggered=='apogee':
                    apogee=t
                    peak_z=float(state[2])
                    if ascent_only:break
                elif triggered=='recovery_trigger':
                    recovery_peak=t
                elif triggered=='landing':landed=True
                elif triggered=='model_limit':out_of_range=True
            if t<=previous+1e-12 and triggered is None:raise ProjectError('飞行积分未推进')
        status='rail_exit' if stop_at_rail_exit and rail_exited else 'apogee' if ascent_only and apogee is not None else 'landed' if landed else 'model_limit' if out_of_range else 'truncated'
        if failed_ascent or (not airborne and t>=motor.burnout_time and not stop_at_rail_exit):
            status=FlightStatus.FAILED_ASCENT.value
            warnings.append('起飞失败，未建立离地上升段。')
        elif landed and not (peak_height>0 and t>lift and (descending_start or apogee is not None and lift<apogee<t)):
            landed=False
            status=FlightStatus.FAILED_ASCENT.value
            warnings.append('轨迹缺少有效上升与下降时序。')
        elif not rail_exited:status='no_rail_exit';warnings.append('未离轨；该次轨迹不能作为正常自由飞行结果。')
        if status=='truncated':warnings.append('达到最大仿真时间，轨迹截断；尚未发生的事件不予推算。')
        if out_of_range:warnings.append('超过大气模型 20000 m 上限，停止积分。')
    if t>=motor.burnout_time and not burnout_recorded:event('burnout',motor.burnout_time,state)
    events.sort(key=lambda e:e['time_s'])
    late=[chute.name for chute in chutes if landed and chute.name not in deployments
          and math.isfinite(due(chute)) and due(chute)>t]
    for name in late:
        warnings.append(('主伞' if name=='main' else '首伞')+'部署晚于落地')
    if landed:phases.append(dict(phase='landed',time_s=t))
    observed={}
    if observation_times is not None:
        observation_times=np.asarray(observation_times,float)
        if observation_times.ndim!=1 or not np.isfinite(observation_times).all():
            raise ProjectError('观测时刻应为有限的一维数组')
        if not landed and np.any(observation_times>t+1e-9):
            raise ProjectError('观测时刻超出积分终点')
        heights=np.zeros_like(observation_times)
        for begin,finish,dense,_ in segments:
            inside=(observation_times>=begin)&(observation_times<=finish)
            if inside.any():
                heights[inside]=np.maximum(0.,dense(observation_times[inside])[2])
        observed['observed_heights_m']=heights.tolist()
    samples=[]
    if retain_samples:
        sample_times=np.unique(np.r_[np.arange(0,t,q['output_step_s']),t,[e['time_s'] for e in events]])
        for ti,value,guided in sample_states(sample_times,segments,rail):
            d=dynamics.evaluate(float(ti),value,guided,True);estimate=d['coefficients'].drag;mass=d['mass']
            row=dict(time_s=float(ti),altitude_m=max(0.,float(value[2])),velocity_m_s=float(value[5]),
                acceleration_m_s2=d['derivative'][5] if lift is not None and ti>=lift else 0.,mass_kg=mass.mass_kg,cg_m=mass.cg_m,inertia_kg_m2=mass.inertia_kg_m2,
                thrust_n=d['thrust'],drag_n=d['drag_vertical'],dynamic_pressure_pa=d['q'],mach=d['mach'],density_kg_m3=d['air'].density,pressure_pa=d['pressure'],
                remaining_propellant_kg=d['remaining'],cd_model=estimate.total,cd_body=dynamics.scale*d['coefficients'].axial,reynolds=d['reynolds'],
                east_m=float(value[0]),north_m=float(value[1]),speed_m_s=math.sqrt(sum(float(v)**2 for v in value[3:6])),velocity_east_m_s=float(value[3]),velocity_north_m_s=float(value[4]),
                axis_east=d['axis'][0],axis_north=d['axis'][1],axis_up=d['axis'][2],omega_east_rad_s=d['omega'][0],omega_north_rad_s=d['omega'][1],omega_up_rad_s=d['omega'][2],
                alpha_deg=math.degrees(d['alpha']),recovery_cda_m2=d['cda'],
                normal_force_n=d['normal_force_n'],pitch_moment_nm=d['pitch_moment_nm'],
                signed_axial=d['signed_axial'],cn=d['cn'])
            for name in ('friction','nose_pressure','fin_pressure','base','body_friction','fin_friction','nose_wave','fin_leading','fin_trailing','fin_interference','launch_lug','transition_pressure'):row['cd_'+name]=dynamics.scale*getattr(estimate,name,0.)
            if landed and abs(ti-t)<1e-8:row['altitude_m']=0.
            samples.append(row)
    if peak_mach>2 and getattr(models.aerodynamics,'mode','constant')=='geometry':warnings.append('马赫数超过2，几何阻力关联式外推，未验证该速度范围。')
    if models.recovery.mode!='none' and not deployments and landed:warnings.append('落地前未满足开伞条件。')
    stable=minimum_margin>0
    speed=math.sqrt(sum(float(v)**2 for v in state[3:6])) if landed else None
    summary=dict(apogee_m=peak_height,max_speed_m_s=peak_speed,max_mach=peak_mach,flight_time_s=t,landing_speed_m_s=speed,
        landing_vertical_speed_m_s=abs(float(state[5])) if landed else None,landing_energy_j=.5*dynamics.mass.at(t).mass_kg*speed**2 if landed else None,
        rail_exit_speed_m_s=next((e['speed_m_s'] for e in events if e['event']=='rail_exit'),None),deployment_altitude_m=next((e['altitude_m'] for e in events if e['event']=='deployment'),None),
        main_deployment_altitude_m=next((e['altitude_m'] for e in events if e['event']=='main_deployment'),None),opening_load_estimate_n=opening_load,
        max_alpha_deg=math.degrees(max_alpha) if alpha_time is not None else None,max_alpha_time_s=alpha_time,max_alpha_dynamic_pressure_pa=alpha_q,
        max_dynamic_pressure_pa=max_q,max_natural_frequency_rad_s=max_frequency,
        minimum_static_margin_cal=minimum_margin,
        minimum_damping_ratio=minimum_damping if math.isfinite(minimum_damping) else None,
        max_rotation_step_period_fraction=max_period_fraction)
    summary.update(**sm_points,phase_metrics=phase_metrics,negative_margin_exposure_cal_pa_s=exposure,
                   free_minimum_static_margin_cal=phase_metrics.get('free',{}).get('minimum_static_margin_cal'),
                   alpha_over_10_duration_s=over10,alpha_over_20_duration_s=over20,
                   alpha_over_5_duration_s=alpha_duration, lateral_impulse_proxy_pa_s=impulse_proxy,
                   alpha_over_5_all_duration_s=alpha_duration_all, lateral_impulse_proxy_all_pa_s=impulse_proxy_all)
    gravity=getattr(models.atmosphere,'gravity',lambda h:9.80665)(launch['altitude_m'])
    summary.update(late_deployments=late,apogee_time_s=apogee,max_alpha_all_deg=max_alpha_all,
        liftoff_thrust_weight_ratio=(motor.at(lift)[0]*dynamics.tf/dynamics.mass.at(lift).mass_kg/gravity if lift is not None and gravity>0 else None),
        launch_thrust_weight_ratio=(motor.total_impulse_ns/motor.burnout_time*dynamics.tf/start['mass'].mass_kg/gravity
            if gravity>0 and motor.burnout_time>0 and hasattr(motor,'total_impulse_ns') else None))
    summary.update({key:rail_diagnostics.get(key) for key in ('rail_exit_alpha_deg','rail_exit_static_margin_cal','rail_exit_wind_speed_m_s','rail_exit_wind_speed_ratio')})
    for prefix in ('deployment','main_deployment'):
        for suffix in ('speed_m_s','airspeed_m_s','flight_path_angle_deg','time_s'):
            summary[prefix+'_'+suffix]=deployment_diagnostics.get(prefix+'_'+suffix)
    summary['deployment_apogee_offset_s']=(abs(summary['deployment_time_s']-apogee)
        if summary['deployment_time_s'] is not None and apogee is not None else None)
    from .validity import assess, messages
    from .risk import assess_flight
    risk=None if env.get('archived_v2') else assess_flight(
        p,motor,env,summary,status,float(state[0]),float(state[1]),cancel,custom)
    assessment=assess(summary,status,p['attitude']['mode'],out_of_range,project=p,environment=env,risk=risk)
    warnings.extend(messages(assessment))
    if physics=='openrocket23':
        warnings.insert(0,'OpenRocket 23.09 实验性兼容模式。软件间的一致程度不能代表实飞精度。')
    return dict(**observed,physics=physics,status=FlightStatus(status).value,valid_subsonic=bool(peak_mach<.8 and not out_of_range),statically_stable=stable,drag_model=getattr(models.aerodynamics,'mode','custom'),attitude_mode=p['attitude']['mode'],
        summary=summary,assessment=assessment,samples=samples,events=events,phases=phases,warnings=warnings,nfev=nfev,east_m=float(state[0]) if landed else None,north_m=float(state[1]) if landed else None)

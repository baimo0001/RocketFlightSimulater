"""Reproduce the 1 m / 8 m/s discrepancy and isolate downstream effects.

Pass a reference folder emitted by OpenRocketReference (CSV + input.properties).
No ablation is a replacement flight model or fitted correction.
"""
import argparse
import copy
import csv
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import numpy as np
from scipy.integrate import solve_ivp
from rocket.kernel import integrate_flight
from rocket.models import build_models
from rocket.motor import build_motor
from tools.validate_3d import wind_project


def read_csv(path):
    with path.open(encoding='utf-8-sig') as stream:
        return list(csv.DictReader(stream))


def interpolate(rows, time, key):
    return float(np.interp(time,[r['time_s'] for r in rows],[r[key] for r in rows]))


def descent(state, cda, atmosphere, mass=.22):
    """Independent 2-D descent ODE, no production dynamics/recovery functions."""
    def rhs(t, y):
        north, height, vn, vz=map(float,y)
        relative=vn+8.;speed=math.hypot(relative,vz)
        factor=.5*atmosphere.at(height).density*cda*speed/mass
        return vn,vz,-factor*relative,-9.80665-factor*vz
    def ground(t,y):return y[1]
    ground.terminal=True;ground.direction=-1
    sol=solve_ivp(rhs,(0,120),state,events=ground,method='DOP853',rtol=1e-11,atol=1e-12,max_step=.05)
    if not len(sol.t_events[0]):raise AssertionError('Independent descent did not land')
    return dict(time_s=float(sol.t[-1]),north_m=float(sol.y[0,-1]))


def diagnose(reference, output):
    output.mkdir(parents=True,exist_ok=True)
    p=wind_project(2.,8.);p['attitude']['mode']='B';p['solver']['output_step_s']=.01
    motor=build_motor(p);models=build_models(p)
    native=read_csv(reference/'trajectory.csv')
    native=[{k:float(v) for k,v in row.items()} for row in native]
    nevents={r['event']:float(r['time_s']) for r in read_csv(reference/'events.csv')}
    nt=nevents['RECOVERY_DEVICE_DEPLOYMENT']
    # Local polynomial derivative on pre-deployment positions; repeat with a
    # smaller window below to bound this reconstruction uncertainty.
    def reference_state(window):
        before=[r for r in native if nt-window<=r['time_s']<=nt]
        tt=np.array([r['time_s']-nt for r in before]);nn=np.array([r['north_m'] for r in before])
        vn=float(np.polyfit(tt,nn,min(3,len(before)-1))[-2])
        return [interpolate(native,nt,'north_m'),interpolate(native,nt,'altitude_m'),vn,
                interpolate(native,nt,'velocity_m_s')]
    nstate=reference_state(.02)
    flight=integrate_flight(p,motor);s=flight['summary']
    a_project=copy.deepcopy(p);a_project['attitude']['mode']='A'
    a_flight=integrate_flight(a_project,motor)
    at=next(e['time_s'] for e in flight['events'] if e['event']=='deployment')
    row=min(flight['samples'],key=lambda r:abs(r['time_s']-at))
    state=[row[k] for k in ('north_m','altitude_m','velocity_north_m_s','velocity_m_s')]
    summary={k:float(v) for k,v in read_csv(reference/'summary.csv')[0].items()}
    cda=p['recovery']['area_m2']*p['recovery']['drag_coefficient']
    body_cda=math.pi*p['body']['diameter_m']**2/4*p['body']['drag_coefficient']
    independent_app=descent(state,cda+body_cda,models.atmosphere)
    independent_reference=descent(nstate,cda,models.atmosphere)
    reconstructed=descent(reference_state(.01),cda,models.atmosphere)
    app_duration=s['flight_time_s']-at
    native_duration=summary['flight_time_s']-nt
    dep_delta=state[0]-nstate[0]
    drift_delta=-8.*(app_duration-native_duration)
    total_delta=flight['north_m']-summary['north_m']
    ablations=[]
    for name in ('baseline','tight_DOP853','chute_only_drag','half_pitch_damping','double_pitch_damping','no_jet_damping'):
        case=copy.deepcopy(p);provider=None
        if name=='tight_DOP853':case['solver'].update(method='DOP853',rtol=1e-11,atol=1e-13,max_step_s=.01)
        elif name=='half_pitch_damping':case['attitude']['pitch_damping_factor']=.5
        elif name=='double_pitch_damping':case['attitude']['pitch_damping_factor']=2.
        elif name=='no_jet_damping':case['attitude']['jet_damping_factor']=0.
        elif name=='chute_only_drag':
            class ChuteOnly:
                mode=models.recovery.mode
                chutes=models.recovery.chutes
                def cd_area_at(self,t,deployments):
                    value=models.recovery.cd_area_at(t,deployments)
                    return value-body_cda if any(at<=t+1e-10 for at in deployments.values()) else value
            provider=replace(models,recovery=ChuteOnly())
        f=flight if name=='baseline' else integrate_flight(case,motor,models=provider,retain_samples=False)
        ablations.append(dict(name=name,apogee_m=f['summary']['apogee_m'],flight_time_s=f['summary']['flight_time_s'],
            north_m=f['north_m'],range_difference=abs(abs(f['north_m'])/summary['distance_m']-1),
            north_change_from_baseline_m=f['north_m']-flight['north_m']))
    report=dict(case='1 m effective rail, 8 m/s steady north wind, 2 cal initial margin, constant Cd=0.5',
        reference_sha256={name:hashlib.sha256((reference/name).read_bytes()).hexdigest() for name in
                          ('input.properties','summary.csv','trajectory.csv','events.csv')},
        app=dict(summary=s,assessment=flight['assessment'],north_m=flight['north_m'],deployment_time_s=at,deployment_state=state),
        openrocket=dict(summary=summary,deployment_time_s=nt,deployment_state=nstate),
        signed_north_difference_m=total_delta,
        decomposition=dict(deployment_position_difference_m=dep_delta,
            steady_wind_descent_duration_difference_m=drift_delta,
            descent_transient_remainder_m=total_delta-dep_delta-drift_delta),
        independent_descent=dict(app=independent_app,reference=independent_reference,
            app_north_residual_m=independent_app['north_m']-flight['north_m'],
            reference_north_residual_m=independent_reference['north_m']-summary['north_m'],
            reference_velocity_window_sensitivity_m=abs(reconstructed['north_m']-independent_reference['north_m'])),
        body_to_chute_cda_ratio=body_cda/cda,ablations=ablations,
        interpretation='Signed-coordinate decomposition is an identity; damping ablations are sensitivities, not proof of a unique aerodynamic cause. No k fitting.')
    observations=[]
    for time in (.25,.5,1.,1.5):
        native_row=min(native,key=lambda r:abs(r['time_s']-time))
        observations.append({key:native_row[key] for key in ('time_s','cp_m','cg_m','alpha_rad')})
    report['reference_cp_observations']=observations
    rail_event=next(e for e in flight['events'] if e['event']=='rail_exit')
    native_rail_time=nevents['LAUNCHROD']
    report['rail_definition_check']=dict(app_effective_length_m=p['launch']['rail_length_m'],
        reference_effective_length_m=summary['effective_rail_m'],app_exit_time_s=rail_event['time_s'],
        reference_exit_time_s=native_rail_time,app_exit_height_m=rail_event['altitude_m'],
        reference_exit_height_m=interpolate(native,native_rail_time,'altitude_m'),
        geometric_angle_deg=math.degrees(math.atan2(8.,s['rail_exit_speed_m_s'])))
    report['A_B_check']=dict(A=dict(summary=a_flight['summary'],north_m=a_flight['north_m']),
        B=dict(summary=s,north_m=flight['north_m']))
    early=[row for row in flight['samples'] if row['time_s']<=2.]
    report['first_two_seconds']=[dict(time_s=row['time_s'],B_alpha_deg=row['alpha_deg'],
        A_alpha_deg=float(np.interp(row['time_s'],[r['time_s'] for r in a_flight['samples']],[r['alpha_deg'] for r in a_flight['samples']])),
        openrocket_alpha_deg=math.degrees(interpolate(native,row['time_s'],'alpha_rad'))) for row in early]
    (output/'short-rail-diagnosis.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    (output/'project.json').write_text(json.dumps(p,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    # Keep all trace values for independent inspection; exclude flight-file metadata.
    with (output/'app-trajectory.csv').open('w',newline='',encoding='utf-8') as stream:
        writer=csv.DictWriter(stream,fieldnames=flight['samples'][0]);writer.writeheader();writer.writerows(flight['samples'])
    from rocket.report import _figure_class
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    fig=_figure_class()(figsize=(9,6),layout='constrained');FigureCanvasAgg(fig)
    ax,bottom=fig.subplots(2,1)
    before=[r for r in flight['samples'] if 0<=r['time_s']<=2.]
    nr=[r for r in native if 0<=r['time_s']<=2.]
    ax.plot([r['time_s'] for r in before],[r['alpha_deg'] for r in before],label='本程序 B档')
    ax.plot([r['time_s'] for r in nr],[math.degrees(r['alpha_rad']) for r in nr],label='OpenRocket 23.09',linestyle='--')
    ar=[r for r in a_flight['samples'] if r['time_s']<=2.]
    ax.plot([r['time_s'] for r in ar],[r['alpha_deg'] for r in ar],label='本程序 A档',linestyle=':')
    ax.axhline(10,color='#b53333',linestyle=':',label='10°筛查线');ax.set(xlabel='点火后时间 / s',ylabel='攻角 / °');ax.legend()
    bottom.plot([r['time_s'] for r in flight['samples']],[r['north_m'] for r in flight['samples']],label='本程序 B档')
    bottom.plot([r['time_s'] for r in native],[r['north_m'] for r in native],label='OpenRocket 23.09',linestyle='--')
    bottom.plot([at,nt],[state[0],nstate[0]],'o',label='各自开伞时刻')
    bottom.set(xlabel='点火后时间 / s',ylabel='北向位移 / m');bottom.legend()
    for a in (ax,bottom):a.grid(alpha=.2)
    fig.savefig(output/'short-rail-diagnosis.png',dpi=140)
    fig.clear()
    print(json.dumps({k:report[k] for k in ('decomposition','independent_descent','ablations')},indent=2))
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();diagnose(args.reference,args.output)

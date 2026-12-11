"""Compare accepted ENU states and controlled normal-force ablations at 1 m / 8 m/s."""
import argparse
import csv
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import numpy as np
from rocket.kernel import integrate_flight
from rocket.models import build_models
from rocket.motor import build_motor
from tools.crossflow_experiment import CrossflowExperiment
from tools.validate_3d import wind_project


STATE_KEYS=('east_m','north_m','altitude_m','velocity_east_m_s','velocity_north_m_s','velocity_m_s',
            'axis_east','axis_north','axis_up','omega_east_rad_s','omega_north_rad_s','omega_up_rad_s')


def read(path):
    with path.open(encoding='utf-8-sig') as stream:
        return [{k:float(v) for k,v in row.items()} for row in csv.DictReader(stream)]


def state_at(rows,time,atmosphere):
    times=[r['time_s'] for r in rows]
    result={key:float(np.interp(time,times,[r[key] for r in rows])) for key in STATE_KEYS}
    a=np.array([result['axis_'+k] for k in ('east','north','up')]);a/=np.linalg.norm(a)
    v=np.array([result[k] for k in ('velocity_east_m_s','velocity_north_m_s','velocity_m_s')])
    relative=v+np.array([0.,8.,0.]);speed=float(np.linalg.norm(relative));air=atmosphere.at(max(0.,result['altitude_m']))
    result.update(time_s=time,alpha_deg=math.degrees(math.acos(float(np.clip(a@relative/speed,-1,1)))),
        axis_tilt_north_deg=math.degrees(math.atan2(a[1],a[2])),speed_m_s=float(np.linalg.norm(v)),
        airspeed_m_s=speed,dynamic_pressure_pa=.5*air.density*speed**2,mach=speed/air.sound_speed,
        flight_path_angle_deg=math.degrees(math.atan2(v[2],math.hypot(*v[:2]))))
    return result


def diagnose(reference,output):
    output.mkdir(parents=True,exist_ok=True)
    states=read(reference/'states.csv');deployment=read(reference/'deployment-states.csv')[0]
    native=read(reference/'trajectory.csv');native_summary=read(reference/'summary.csv')[0]
    with (reference/'events.csv').open() as stream:events={r['event']:float(r['time_s']) for r in csv.DictReader(stream)}
    p=wind_project(2.,8.);p['attitude']['mode']='B';p['solver']['output_step_s']=.005
    models=build_models(p);motor=build_motor(p)
    variants={'baseline':None,'crossflow_fixed_cp':dict(fixed_cp=True),'crossflow_moving_cp':{},
              'crossflow_low_speed':dict(low_speed=True),'crossflow_sinc_fin_cap':dict(low_speed=True,finite_angle=True)}
    flights={};results=[];aeros={}
    for name,options in variants.items():
        aero=models.aerodynamics if options is None else CrossflowExperiment(models.aerodynamics,p['body'],**options)
        aeros[name]=aero
        f=integrate_flight(p,motor,models=replace(models,aerodynamics=aero));flights[name]=f
        at=next(e['time_s'] for e in f['events'] if e['event']=='deployment')
        snapshot=state_at(f['samples'],at,models.atmosphere)
        results.append(dict(name=name,apogee_m=f['summary']['apogee_m'],flight_time_s=f['summary']['flight_time_s'],
            north_m=f['north_m'],landing_distance_difference=abs(abs(f['north_m'])/native_summary['distance_m']-1),
            deployment=snapshot,model_flags=f['assessment']['model_flags']))
    native_deployment=state_at([deployment],deployment['time_s'],models.atmosphere)
    checkpoints=[]
    for time in (.2,.25,.3,.5,.75,1.,1.5,2.,4.,6.):
        ref=state_at(states,time,models.atmosphere)
        checkpoints.append(dict(time_s=time,openrocket=ref,
            variants={name:state_at(f['samples'],time,models.atmosphere) for name,f in flights.items()}))
    # State capture is read-only. Check the exported branch and status coordinates
    # at common times; event scheduling callbacks may lag recorded events by 1 ms.
    consistency=max(abs(float(np.interp(r['time_s'],[s['time_s'] for s in states],[s[key] for s in states]))-r[key])
        for r in native if .2<=r['time_s']<=2. for key in ('north_m','altitude_m'))
    sweep=[]
    for row in read(reference/'normal-force-sweep.csv'):
        alpha=math.radians(row['alpha_deg']);line=dict(row)
        for name,aero in aeros.items():
            c=aero.coeffs(row['mach'],1e6,alpha)
            line[name+'_cn']=c.normal_gradient*alpha;line[name+'_force_cp_m']=c.cp_m
        line['openrocket_force_cp_m']=row['cm_nose']*p['body']['diameter_m']/row['cn'] if row['cn'] else row['cp_m']
        sweep.append(line)
    convergence=[]
    for name in ('baseline','crossflow_moving_cp','crossflow_sinc_fin_cap'):
        from copy import deepcopy
        tight=deepcopy(p);tight['solver'].update(method='DOP853',rtol=1e-10,atol=1e-12,max_step_s=.002)
        tight['attitude']['max_step_s']=.002
        check=integrate_flight(tight,motor,models=replace(models,aerodynamics=aeros[name]),retain_samples=False)
        base=flights[name]
        convergence.append(dict(name=name,landing_delta_m=check['north_m']-base['north_m'],
            apogee_delta_m=check['summary']['apogee_m']-base['summary']['apogee_m']))
    report=dict(case='1 m effective rail, 8 m/s uniform north wind, 2 cal, Cd=0.5, no k fitting',
        source_equation='Niskanen 2013 eqs. 3.19, 3.26-3.27; K=1.1',
        source_url='https://openrocket.sourceforge.net/techdoc.pdf',
        reference_version='OpenRocket 23.09; JDK 17',
        reference_sha256={name:hashlib.sha256((reference/name).read_bytes()).hexdigest() for name in
            ('input.properties','states.csv','deployment-states.csv','trajectory.csv','summary.csv','normal-force-sweep.csv')},
        reference_state_branch_max_position_difference_m=consistency,
        openrocket=dict(summary=native_summary,deployment=native_deployment,recorded_deployment_event_s=events['RECOVERY_DEVICE_DEPLOYMENT']),
        variants=results,checkpoints=checkpoints,normal_force_sweep=sweep,convergence=convergence,
        controls='Axial drag, k, mass, inertia, wind and recovery unchanged. Production pitch/jet damping held fixed in every aero ablation.',
        scope='Developer-only experiment, not a shipped model; body lift alone is not the full OpenRocket normal-force law.')
    (output/'crossflow-diagnosis.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    with (output/'crossflow-force-sweep.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=sweep[0]);writer.writeheader();writer.writerows(sweep)
    early=[]
    for time in np.arange(.19,2.00001,.01):
        records={'openrocket':state_at(states,float(time),models.atmosphere),
                 **{name:state_at(f['samples'],float(time),models.atmosphere) for name,f in flights.items()}}
        early += [dict(model=name,**row) for name,row in records.items()]
    with (output/'crossflow-first-two-seconds.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=early[0]);writer.writeheader();writer.writerows(early)
    from rocket.report import _figure_class
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    fig=_figure_class()(figsize=(11,8),layout='constrained');FigureCanvasAgg(fig);axes=fig.subplots(2,2)
    selected=(('baseline','原模型'),('crossflow_moving_cp','横流力与力矩'),('crossflow_sinc_fin_cap','横流 + 头锥正弦项 + 尾翼限幅'),('openrocket','OpenRocket 23.09'))
    for ax,key,label in zip(axes.flat,('alpha_deg','axis_tilt_north_deg','velocity_north_m_s','north_m'),
            ('攻角 / °','箭轴向北倾角 / °','北向地速 / (m/s)','北向位置 / m')):
        for name,title in selected:
            rows=[r for r in early if r['model']==name]
            ax.plot([r['time_s'] for r in rows],[r[key] for r in rows],label=title,linestyle='--' if name=='openrocket' else '-')
        ax.set(xlabel='点火后时间 / s',ylabel=label);ax.grid(alpha=.2)
    axes[0,0].legend(fontsize=8);fig.savefig(output/'crossflow-first-two-seconds.png',dpi=150);fig.clear()
    print(json.dumps(dict(variants=results,convergence=convergence,reference_deployment=native_deployment,
                         reference_state_branch_max_position_difference_m=consistency),ensure_ascii=False,indent=2))
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();diagnose(args.reference,args.output)

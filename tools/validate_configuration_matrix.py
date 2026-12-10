"""Configuration/wind diagnostics, with separate numerical and input checks.

OpenRocket differences are model diagnostics, not measured prediction errors.
Use --require-targets only when explicitly enforcing the diagnostic thresholds.
"""
import argparse
import copy
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import numpy as np
from scipy.optimize import brentq
from rocket.aerodynamics import stability_coefficients
from rocket.kernel import integrate_flight
from rocket.mass import MassModel
from rocket.motor import build_motor
from rocket.project import validate_project
from tools.validate_3d import wind_project
from verify_openrocket import make_properties

VARIANTS = {
    'baseline': {},
    'short_nose': {'nose_length_m': .10},
    'long_nose': {'nose_length_m': .30},
    'wide_body': {'diameter_m': .07},
    'slender_body': {'diameter_m': .04},
    'four_fins': {'fin_count': 4},
    'two_lugs': {'launch_lug_count': 2},
    'no_rail': {'rail_length_m': 0.},
    'long_rail': {'rail_length_m': 3.},
    'ellipsoid': {'nose_shape': 'ellipsoid'},
    'parabolic': {'nose_shape': 'parabolic'},
    'tail_contraction': {'transition_length_m': .05, 'aft_diameter_m': .035},
    'middle_contraction': {'transition_length_m': .1, 'transition_position_m': .4, 'aft_diameter_m': .035},
    'near_mach_078': {'target_mach': .78},
    'near_mach_082': {'target_mach': .82},
}


def set_margin(project, margin=2.):
    """Redistribute fixed airframe mass between two explicit ballast stations."""
    body, motor = project['body'], project['motor']
    airframe = sum(part['mass_kg'] for part in body['parts'])
    total = airframe+motor['dry_mass_kg']+motor['propellant_mass_kg']
    target = stability_coefficients(body)[1]-margin*body['diameter_m']
    target_airframe = (total*target-motor['dry_mass_kg']*motor['position_m']
                       -motor['propellant_mass_kg']*motor['propellant_position_m'])/airframe
    fore, aft = .05, .8
    rear_mass = airframe*(target_airframe-fore)/(aft-fore)
    if not 0 < rear_mass < airframe:
        raise ValueError('Requested margin is outside the ballast fixture range')
    body['parts']=[dict(name='前部配重',mass_kg=airframe-rear_mass,position_m=fore,length_m=.04,radius_m=body['diameter_m']/2),
                   dict(name='后部配重',mass_kg=rear_mass,position_m=aft,length_m=.04,radius_m=body['diameter_m']/2)]


def configurations(selected=None):
    for name, changes in VARIANTS.items():
        if selected and name not in selected:
            continue
        p=wind_project(2.,0.);p['name']=name;p['attitude']['mode']='B'
        p['body']['drag_model']='geometry';p['solver'].update(rtol=1e-8,atol=1e-10,output_step_s=.02,max_time_s=600.)
        p['body'].update({k:v for k,v in changes.items() if k not in ('rail_length_m','target_mach')})
        if 'rail_length_m' in changes:p['launch']['rail_length_m']=changes['rail_length_m']
        if 'target_mach' in changes:p['motor']['propellant_mass_kg']=.06
        set_margin(p);validate_project(p)
        if 'target_mach' in changes:
            original=copy.deepcopy(p['motor']['curve'])
            def peak(scale):
                p['motor']['curve']=[[row[0],row[1]*scale,*row[2:]] for row in original]
                return integrate_flight(p,build_motor(p),retain_samples=False,ascent_only=True)['summary']['max_mach']
            scale=brentq(lambda value:peak(value)-changes['target_mach'],1.,12.,xtol=1e-5)
            peak(scale)
        yield name,p


def reference_properties(project, matched, wind):
    text=make_properties(project,matched,mass_step_s=.0005)
    parts=project['body']['parts'];airframe=sum(part['mass_kg'] for part in parts)
    cg=sum(part['mass_kg']*part['position_m'] for part in parts)/airframe
    inertia=sum(part['mass_kg']*(part.get('length_m',0.)**2/12+part.get('radius_m',0.)**2/2+(part['position_m']-cg)**2) for part in parts)
    mass=MassModel(project,build_motor(project));recovery=project['recovery']
    values=dict(spatial='true',wind=wind,recovery_area=recovery['area_m2'],recovery_cd=recovery['drag_coefficient'],
                recovery_delay=recovery['delay_s'],effective_rail=project['launch']['rail_length_m'],
                inertia_airframe=inertia,inertia_motor_x=project['motor']['position_m'],
                inertia_propellant_x=mass.fuel_x,inertia_propellant_intrinsic=mass.fuel_intrinsic,output_step=.01)
    return text+'\n'+'\n'.join(f'{key}={value}' for key,value in values.items())+'\n'


def trace_difference(flight, directory):
    with (directory/'trajectory.csv').open() as stream:
        native=[row for row in csv.DictReader(stream) if float(row['velocity_m_s'])>1. and math.isfinite(float(row['cd_axial']))]
    if not native:return None
    samples=flight['samples'];times=[r['time_s'] for r in samples];cd=[r['cd_body'] for r in samples]
    predicted=np.interp([float(r['time_s']) for r in native],times,cd)
    reference=np.array([float(r['cd_axial']) for r in native]);weights=np.array([float(r['velocity_m_s'])**2 for r in native])
    mean=float(np.average(reference,weights=weights))
    return dict(points=len(native),ascent_vertical_speed_squared_weighted_relative_rmse=float(np.sqrt(np.average((predicted-reference)**2,weights=weights))/max(abs(mean),1e-12)))


def metric_differences(app, native):
    return dict(apogee_relative_difference=abs(app['apogee_m']-native['apogee_m'])/max(abs(native['apogee_m']),1.),
                flight_time_relative_difference=abs(app['flight_time_s']-native['flight_time_s'])/max(abs(native['flight_time_s']),1.),
                landing_distance_relative_difference=abs(app['distance_m']-native['distance_m'])/max(abs(native['distance_m']),1.))


def numerical_checks(cases):
    rows=[]
    for name, original in cases:
        if name not in ('ellipsoid','parabolic','middle_contraction','near_mach_082'):continue
        p=copy.deepcopy(original);p['wind']['speed_m_s']=5.
        values={}
        for method,rtol,atol in [('LSODA',1e-8,1e-10),('DOP853',1e-10,1e-12)]:
            p['solver'].update(method=method,rtol=rtol,atol=atol)
            f=integrate_flight(p,build_motor(p),retain_samples=False)
            if f['status']!='landed':raise ValueError(f'Numerical check did not land: {name}/{method}')
            values[method]={**f['summary'],'distance_m':math.hypot(f['east_m'],f['north_m'])}
        differences=metric_differences(values['LSODA'],values['DOP853'])
        rows.append(dict(case=name,wind_m_s=5.,**differences,pass_=max(differences.values())<1e-4))
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install',type=Path,required=True)
    parser.add_argument('--output',type=Path,default=Path('validation/configuration-matrix'))
    parser.add_argument('--case',action='append',choices=VARIANTS)
    parser.add_argument('--winds',nargs='+',type=float,default=[2.,5.,8.])
    parser.add_argument('--modes',nargs='+',choices=['matched','geometry'],default=['matched','geometry'])
    parser.add_argument('--java',default='java');parser.add_argument('--javac',default='javac')
    parser.add_argument('--require-targets',action='store_true')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    jar=args.install/'OpenRocket.jar';root=Path(__file__).resolve().parents[1]
    subprocess.run([args.javac,'--release','17','-encoding','UTF-8','-cp',str(jar),'-d',str(args.output),str(root/'tools/OpenRocketReference.java')],check=True)
    cases=list(configurations(args.case));rows=[];errors=[]
    for name,original in cases:
        for wind in args.winds:
            for mode in args.modes:
                p=copy.deepcopy(original);p['wind']['speed_m_s']=wind
                p['body']['drag_model']='constant' if mode=='matched' else 'geometry'
                directory=args.output/f'{name}_wind_{wind:g}_{mode}';directory.mkdir(exist_ok=True)
                (directory/'project.json').write_text(json.dumps(p,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
                (directory/'input.properties').write_text(reference_properties(p,mode=='matched',wind))
                try:
                    flight=integrate_flight(p,build_motor(p))
                    if flight['status']!='landed':raise ValueError('Application status: '+flight['status'])
                    result=subprocess.run([args.java,'-Djava.awt.headless=true','-Dfile.encoding=UTF-8',
                        '-Djava.util.prefs.userRoot='+str(args.output/'preferences'),'--add-opens=java.base/java.lang=ALL-UNNAMED',
                        '-cp',os.pathsep.join([str(args.output),str(jar)]),'OpenRocketReference',str(directory/'input.properties'),str(directory)],
                        text=True,capture_output=True,timeout=180)
                    (directory/'run.log').write_text(result.stdout+'\n'+result.stderr)
                    if result.returncode:raise RuntimeError(result.stderr[-1500:])
                    with (directory/'summary.csv').open() as stream:native={k:float(v) for k,v in next(csv.DictReader(stream)).items()}
                    mass=MassModel(p,build_motor(p)).at(native['initial_time_s'])
                    input_errors=dict(mass_kg=abs(mass.mass_kg-native['initial_mass_kg']),cg_m=abs(mass.cg_m-native['initial_cg_m']),
                                      inertia_relative=abs(mass.inertia_kg_m2/native['initial_inertia_kg_m2']-1))
                    checks=dict(mass=abs(mass.mass_kg-native['initial_mass_kg'])<1e-7,
                        cg=abs(mass.cg_m-native['initial_cg_m'])<1e-7,
                        inertia=abs(mass.inertia_kg_m2/native['initial_inertia_kg_m2']-1)<1e-6,
                        impulse=abs(build_motor(p).total_impulse_ns/native['total_impulse_ns']-1)<1e-6,
                        effective_rail=abs(native['effective_rail_m']-p['launch']['rail_length_m'])<1e-9)
                    if not all(checks.values()):raise ValueError('Matched input checks failed: '+str(checks))
                    app={**flight['summary'],'east_m':flight['east_m'],'north_m':flight['north_m'],
                         'distance_m':math.hypot(flight['east_m'],flight['north_m'])}
                    differences=metric_differences(app,native)
                    targets=dict(apogee=differences['apogee_relative_difference']<=.05,
                        flight_time=differences['flight_time_relative_difference']<=.05,
                        distance=differences['landing_distance_relative_difference']<=.10)
                    row=dict(case=name,mode=mode,wind_m_s=wind,geometry={k:p['body'].get(k) for k in ('diameter_m','length_m','nose_length_m','nose_shape','fin_count','launch_lug_count','transition_length_m','transition_position_m','aft_diameter_m')},
                        rail_length_m=p['launch']['rail_length_m'],app=app,openrocket=native,matched_input_checks=checks,
                        matched_input_errors=input_errors,**differences,diagnostic_targets=targets,all_diagnostic_targets_pass=all(targets.values()),
                        axial_cd_trace=trace_difference(flight,directory),model_warnings=flight['warnings'],
                        reference_warnings=(directory/'warnings.txt').read_text())
                    rows.append(row)
                    print(f"{name}/{wind:g}/{mode}: h {differences['apogee_relative_difference']:.2%}, t {differences['flight_time_relative_difference']:.2%}, range {differences['landing_distance_relative_difference']:.2%}",flush=True)
                except Exception as exc:
                    errors.append(dict(case=name,mode=mode,wind_m_s=wind,error=str(exc)))
                    print(f'{name}/{wind:g}/{mode}: ERROR {exc}',flush=True)
                (args.output/'partial.json').write_text(json.dumps(dict(rows=rows,errors=errors),ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    convergence=numerical_checks(cases)
    report=dict(reference='OpenRocket 23.09, diagnostic comparison only',jar_sha256=hashlib.sha256(jar.read_bytes()).hexdigest(),
        case_count=len(cases),requested_flights=len(cases)*len(args.winds)*len(args.modes),completed_flights=len(rows),
        diagnostic_thresholds=dict(apogee=.05,flight_time=.05,distance=.10,distance_denominator_floor_m=1.),
        passed_diagnostic_flights=sum(row['all_diagnostic_targets_pass'] for row in rows),
        numerical_convergence=convergence,rows=rows,errors=errors)
    (args.output/'comparison.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    with (args.output/'comparison.csv').open('w',encoding='utf-8',newline='') as stream:
        fields=['case','mode','wind_m_s','rail_length_m','apogee_relative_difference','flight_time_relative_difference','landing_distance_relative_difference','all_diagnostic_targets_pass']
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows({key:row[key] for key in fields} for row in rows)
    if errors or any(not row['pass_'] for row in convergence):return 1
    return int(args.require_targets and any(not row['all_diagnostic_targets_pass'] for row in rows))


if __name__=='__main__':raise SystemExit(main())

"""Reproducible attitude-channel, solver and A/B wind-sweep validation."""
import argparse
import copy
from dataclasses import replace
import json
import math
from pathlib import Path
from time import perf_counter
import numpy as np
from scipy.integrate import solve_ivp
from rocket.atmosphere import AirState, G0
from rocket.dynamics import FlightDynamics
from rocket.kernel import integrate_flight
from rocket.mass import MassModel
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.project import default_project
from rocket.aerodynamics import stability_coefficients


def isolated_rotation():
    p=default_project();p['attitude']['mode']='B';motor=build_motor(p)
    mass=MassModel(p,motor).at(.5)
    class FixedMass:
        def at(self,t):return mass
    class FixedAir:
        def at(self,z):return AirState(.8,101325.,288.15,340.)
        def gravity(self,z):return G0
    class NoThrust:
        def at(self,t):return 0.,0.,None
    models=replace(build_models(p),mass=FixedMass(),atmosphere=FixedAir())
    dynamics=FlightDynamics(p,NoThrust(),{},models,(0.,0.,1.),{})
    # The full-angle law tends to the analytic linear oscillator as theta -> 0.
    theta0=.0002;initial=[math.sin(theta0),0.,math.cos(theta0),0.,0.,0.]
    def state(rot):return [0.,0.,100.,0.,0.,50.,*rot]
    rotation=dynamics.evaluate(0.,state(initial),False,True)['rotation']
    omega=rotation.natural_frequency_rad_s;zeta=rotation.damping_ratio
    assert 0<zeta<1
    damped=omega*math.sqrt(1-zeta*zeta);beta=zeta*omega
    duration=6/beta;times=np.linspace(0,duration,5001)
    solution=solve_ivp(lambda t,y:dynamics.evaluate(t,state(y))[6:],(0,duration),initial,
        method='DOP853',max_step=2*math.pi/omega/50,rtol=1e-10,atol=1e-12,dense_output=True)
    values=solution.sol(times);angles=np.arctan2(values[0],values[2])
    analytic=theta0*np.exp(-beta*times)*(np.cos(damped*times)+beta/damped*np.sin(damped*times))
    crossing=np.flatnonzero((angles[:-1]>0)&(angles[1:]<=0))
    roots=[]
    from scipy.optimize import brentq
    for index in crossing:
        roots.append(brentq(lambda t:math.atan2(solution.sol(t)[0],solution.sol(t)[2]),times[index],times[index+1]))
    period=float(np.mean(np.diff(roots)))
    expected_period=2*math.pi/damped
    return dict(stiffness_nm_rad=rotation.stiffness_nm_rad,damping_nms_rad=rotation.damping_nms_rad,
        inertia_kg_m2=mass.inertia_kg_m2,natural_frequency_rad_s=omega,damping_ratio=zeta,
        damped_frequency_rad_s=damped,envelope_decay_rate_s=beta,
        analytic_period_s=expected_period,numeric_period_s=period,
        period_relative_error=abs(period/expected_period-1),
        max_angle_error_rad=float(np.max(abs(angles-analytic))))


def wind_project(margin, speed):
    p=default_project();p['name']=f'margin_{margin:g}_wind_{speed:g}'
    p['wind'].update(mode='constant',speed_m_s=speed,direction_deg=0.,gust_enabled=False)
    p['launch']['variable_gravity']=False
    p['recovery'].update(inflation_time_s=0.,delay_s=.5)
    p['solver'].update(rtol=1e-9,atol=1e-11)
    cp=stability_coefficients(p['body'])[1];target=cp-margin*p['body']['diameter_m']
    airframe=sum(part['mass_kg'] for part in p['body']['parts'])
    m=p['motor'];mass=airframe+m['dry_mass_kg']+m['propellant_mass_kg']
    cg=(mass*target-m['dry_mass_kg']*m['position_m']-m['propellant_mass_kg']*m['propellant_position_m'])/airframe
    rear=airframe*(cg-.05)/(.8-.05)
    assert 0<rear<airframe
    p['body']['parts']=[dict(name='前部配重',mass_kg=airframe-rear,position_m=.05,length_m=.04,radius_m=.025),
                        dict(name='后部配重',mass_kg=rear,position_m=.8,length_m=.04,radius_m=.025)]
    return p


def wind_scan():
    rows=[]
    for margin in (1.,2.,3.):
        for speed in (2.,5.,8.):
            p=wind_project(margin,speed);motor=build_motor(p);modes={}
            for mode in ('A','B'):
                p['attitude']['mode']=mode;started=perf_counter()
                f=integrate_flight(p,motor,retain_samples=False)
                modes[mode]=dict(**f['summary'],status=f['status'],east_m=f['east_m'],north_m=f['north_m'],
                    distance_m=math.hypot(f['east_m'],f['north_m']),elapsed_s=perf_counter()-started)
            a,b=modes['A'],modes['B']
            rows.append(dict(stability_cal=margin,wind_m_s=speed,A=a,B=b,
                apogee_relative_difference=abs(a['apogee_m']/b['apogee_m']-1),
                flight_time_relative_difference=abs(a['flight_time_s']/b['flight_time_s']-1),
                landing_distance_relative_difference=abs(a['distance_m']-b['distance_m'])/max(b['distance_m'],1.),
                landing_position_relative_difference=math.hypot(a['east_m']-b['east_m'],a['north_m']-b['north_m'])/max(b['distance_m'],1.)))
    return rows


def solver_comparison():
    rows=[]
    for mode in ('A','B'):
        p=wind_project(2,5);p['attitude']['mode']=mode;motor=build_motor(p)
        for method in ('DOP853','LSODA','Radau'):
            p['solver']['method']=method;started=perf_counter();f=integrate_flight(p,motor,retain_samples=False)
            rows.append(dict(mode=mode,method=method,elapsed_s=perf_counter()-started,nfev=f['nfev'],
                apogee_m=f['summary']['apogee_m'],flight_time_s=f['summary']['flight_time_s'],
                east_m=f['east_m'],north_m=f['north_m'],period_fraction=f['summary']['max_rotation_step_period_fraction']))
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    isolated=isolated_rotation();assert isolated['max_angle_error_rad']<1e-7 and isolated['period_relative_error']<1e-6
    report=dict(rotation=isolated,solvers=solver_comparison(),wind_scan=wind_scan())
    report['recommended_montecarlo_mode']='B' if any(r['landing_position_relative_difference']>.05 for r in report['wind_scan']) else 'A'
    (args.output/'validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()

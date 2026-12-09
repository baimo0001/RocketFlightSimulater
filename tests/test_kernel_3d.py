import copy
from dataclasses import replace
import math
import unittest
import json
from pathlib import Path
import numpy as np
from rocket.atmosphere import AirState, G0
from rocket.aerodynamics import AeroCoefficients, DragEstimate
from rocket.dynamics import FlightDynamics
from rocket.kernel import integrate_flight
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.project import default_project
from rocket.wind import ConstantWind


class CoastMotor:
    time=np.array([0.,1e-9]);remaining=np.array([0.,0.]);mode='coast'
    duration=burnout_time=0.
    def at(self,t):return 0.,0.,None


class UniformAir:
    def __init__(self,density):self.density=density
    def at(self,z):return AirState(self.density,101325.,288.15,340.)
    def gravity(self,z):return G0


class NoNormal:
    mode='constant'
    def __init__(self,cd):self.cd=cd
    def coeffs(self,mach,re,alpha,powered=False):
        return AeroCoefficients(self.cd,0.,.7,DragEstimate(self.cd,0.,0.,0.,0.,re))


class KernelAnalyticTests(unittest.TestCase):
    def setUp(self):
        self.p=default_project();self.p['motor']['dry_mass_kg']=.1
        self.p['body']['parts']=[dict(name='mass',mass_kg=.9,position_m=.4)]
        self.p['recovery']['mode']='none';self.p['solver'].update(method='DOP853',rtol=1e-9,atol=1e-11)

    def test_vacuum_range_and_apogee(self):
        p=self.p;motor=CoastMotor();models=replace(build_models(p),atmosphere=UniformAir(0.))
        f=integrate_flight(p,motor,models=models,initial_state=[0.,0.,0.,40.,0.,30.])
        self.assertEqual(f['status'],'landed')
        self.assertLessEqual(f['summary']['max_rotation_step_period_fraction'],.05000000001)
        self.assertAlmostEqual(f['east_m'],2*40*30/G0,places=7)
        self.assertAlmostEqual(f['summary']['apogee_m'],30**2/(2*G0),places=7)

    def test_quadratic_vertical_coast_closed_apogee(self):
        p=self.p;motor=CoastMotor();p['body']['drag_coefficient']=.5
        models=replace(build_models(p),atmosphere=UniformAir(1.2),aerodynamics=NoNormal(.5))
        k=.5*1.2*.5*math.pi*p['body']['diameter_m']**2/4
        expected=math.log1p(k*80**2/G0)/(2*k)
        for method in ('DOP853','LSODA','Radau'):
            p['solver']['method']=method
            f=integrate_flight(p,motor,models=models,initial_state=[0.,0.,0.,0.,0.,80.],ascent_only=True)
            self.assertLess(abs(f['summary']['apogee_m']/expected-1),1e-7)

    def test_terminal_descent_drift_equals_wind_times_duration(self):
        p=self.p;motor=CoastMotor();p['recovery'].update(mode='motor_delay',delay_s=0.,inflation_time_s=0.)
        p['motor']['ejection_delay_s']=0.
        models=replace(build_models(p),atmosphere=UniformAir(1.2),wind=ConstantWind(4.,0.),aerodynamics=NoNormal(0.))
        terminal=math.sqrt(2*G0/(1.2*.12*1.2))
        f=integrate_flight(p,motor,models=models,initial_state=[0.,0.,1000.,4.,0.,-terminal])
        self.assertAlmostEqual(f['east_m'],4*f['summary']['flight_time_s'],places=7)
        self.assertAlmostEqual(f['summary']['flight_time_s'],1000/terminal,places=7)
        self.assertAlmostEqual(f['summary']['landing_speed_m_s'],math.hypot(4,terminal),places=7)
        self.assertAlmostEqual(f['summary']['landing_energy_j'],.5*(16+terminal**2),places=7)


class AttitudeAndEventTests(unittest.TestCase):
    def test_three_argument_aero_provider_and_custom_cp_control_stability(self):
        p=default_project();p['solver']['max_time_s']=.2;motor=build_motor(p)
        class ThreeArgumentAero:
            def coeffs(self,mach,reynolds,alpha):return (.4,8.,.01)
        models=replace(build_models(p),aerodynamics=ThreeArgumentAero())
        f=integrate_flight(p,motor,models=models)
        self.assertFalse(f['statically_stable'])
        self.assertLess(f['summary']['minimum_static_margin_cal'],0.)

    def test_zero_wind_a_b_match_frozen_one_dimensional_trace_pointwise(self):
        from rocket.project import without_source_fields
        fixture=json.loads((Path(__file__).parent/'fixtures/zero_wind_v1_3_0_trace.json').read_text())
        ref=np.array(fixture['samples']);p=without_source_fields(fixture['project']);motor=build_motor(p)
        for mode in ('A','B'):
            p['attitude']['mode']=mode;f=integrate_flight(p,motor)
            for index,key in enumerate(fixture['columns'][1:],1):
                values=np.interp(ref[:,0],[r['time_s'] for r in f['samples']],[r[key] for r in f['samples']])
                self.assertLess(float(np.max(abs(values-ref[:,index])))/max(float(np.max(abs(ref[:,index]))),1e-12),1e-4,(mode,key))

    def test_stable_torque_and_jet_damping_signs(self):
        p=default_project();p['attitude']['mode']='B';m=build_motor(p);models=build_models(p)
        dynamics=FlightDynamics(p,m,{},models,(0,0,1),{})
        y=[0.,0.,100.,3.,0.,50.,0.,0.,1.,0.,0.,0.]
        derivative=dynamics.evaluate(.5,y)
        self.assertGreater(derivative[10],0.)
        y[9]=2.;p['attitude']['jet_damping_factor']=0.;one=dynamics.evaluate(.5,y)[9]
        p['attitude']['jet_damping_factor']=1.;two=dynamics.evaluate(.5,y)[9]
        self.assertLess(two,one)

    def test_axis_norm_no_roll_and_zero_speed(self):
        p=default_project();p['attitude']['mode']='B';p['wind'].update(mode='constant',speed_m_s=3.)
        f=integrate_flight(p,build_motor(p))
        for s in f['samples']:
            a=[s['axis_east'],s['axis_north'],s['axis_up']]
            w=[s['omega_east_rad_s'],s['omega_north_rad_s'],s['omega_up_rad_s']]
            self.assertAlmostEqual(sum(v*v for v in a),1.,places=12)
            self.assertAlmostEqual(sum(x*y for x,y in zip(a,w)),0.,places=11)
        self.assertEqual(f['status'],'landed')

    def test_zero_angle_a_and_b_have_common_translation_solution(self):
        p=default_project();p['solver']['method']='DOP853';m=build_motor(p)
        a=integrate_flight(p,m);p['attitude']['mode']='B';b=integrate_flight(p,m)
        for key in ('apogee_m','flight_time_s','landing_speed_m_s'):
            self.assertLess(abs(a['summary'][key]/b['summary'][key]-1),1e-6)

    def test_engine_delay_main_altitude_and_smooth_inflation(self):
        p=default_project();p['recovery'].update(mode='motor_delay',delay_s=0.,inflation_time_s=.7)
        p['motor']['ejection_delay_s']=3.
        p['recovery']['main'].update(enabled=True,deploy_altitude_m=30.,area_m2=.2)
        f=integrate_flight(p,build_motor(p));events={e['event']:e for e in f['events']}
        self.assertAlmostEqual(events['deployment']['time_s'],4.5,places=8)
        self.assertAlmostEqual(events['main_deployment']['altitude_m'],30.,places=6)
        self.assertGreater(f['summary']['opening_load_estimate_n'],0.)
        self.assertIn('inflation',[s['phase'] for s in f['phases']])
        self.assertEqual(f['phases'][-1]['phase'],'landed')

    def test_solver_and_tolerance_convergence(self):
        p=default_project();p['wind'].update(mode='power',speed_m_s=3.)
        p['solver'].update(method='DOP853',rtol=1e-9,atol=1e-11)
        motor=build_motor(p);a=integrate_flight(p,motor)
        p['solver'].update(method='LSODA',rtol=1e-10,atol=1e-12,max_step_s=.02)
        b=integrate_flight(p,motor)
        for key in ('apogee_m','flight_time_s','landing_speed_m_s'):
            self.assertLess(abs(a['summary'][key]/b['summary'][key]-1),1e-4)
        self.assertLess(math.hypot(a['east_m']-b['east_m'],a['north_m']-b['north_m'])/math.hypot(a['east_m'],a['north_m']),1e-4)

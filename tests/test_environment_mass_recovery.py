import copy
import json
import math
import tempfile
from pathlib import Path
import unittest
import numpy as np
from rocket.atmosphere import StandardAtmosphere, dynamic_viscosity, gravity
from rocket.wind import ProfileWind
from rocket.models import build_models
from rocket.mass import MassModel
from rocket.recovery import RecoverySystem
from rocket.aerodynamics import Aerodynamics
from rocket.analysis import analyze
from rocket.motor import build_motor, read_eng
from rocket.project import default_project, load_project, save_project, validate_project


class EnvironmentTests(unittest.TestCase):
    def test_montecarlo_speed_direction_rotates_the_whole_wind_table(self):
        p=default_project();p['wind'].update(mode='table',reference_height_m=10.,table=[[0.,0.,-2.],[100.,0.,-4.]])
        nominal=build_models(p).wind.velocity(0,(0,0,10))
        self.assertAlmostEqual(nominal[1],-2.2)
        sampled=build_models(p,dict(wind_east_m_s=4.4,wind_north_m_s=0.)).wind
        self.assertAlmostEqual(sampled.velocity(0,(0,0,10))[0],4.4)
        self.assertAlmostEqual(sampled.velocity(0,(0,0,100))[0],8.)

    def test_ground_pressure_offset_viscosity_and_gravity(self):
        air = StandardAtmosphere(ground_altitude_m=2500,ground_pressure_pa=75000,
                                 temperature_offset_k=12,variable_gravity=True)
        state=air.at(2500)
        self.assertAlmostEqual(state.pressure,75000,places=8)
        self.assertAlmostEqual(state.temperature,288.15+12-.0065*2500)
        self.assertAlmostEqual(dynamic_viscosity(273.15),1.716e-5)
        self.assertGreater(air.at(500).viscosity,air.at(10000).viscosity)
        self.assertLess(gravity(10000),gravity(0))
        self.assertLess(air.at(5000).density,state.density)

    def test_power_reference_and_vector_table_interpolation(self):
        w=ProfileWind(3,4,reference_height_m=10,shear_exponent=.14)
        self.assertEqual(w.velocity(0,(0,0,10)),(3.,4.,0.))
        self.assertAlmostEqual(w.velocity(0,(0,0,100))[0],3*10**.14)
        table=ProfileWind(table=[[0,1,2],[100,3,8]])
        self.assertEqual(table.velocity(9,(0,0,50)),(2.,5.,0.))
        self.assertEqual(table.velocity(0,(0,0,200)),(3.,8.,0.))

    def test_ou_is_stationary_correlated_and_independent_of_rhs_order(self):
        kwargs=dict(gust_sigma_m_s=.6,gust_tau_s=2.,seed=918,duration_s=2000,gust_step_s=.1)
        a,b=ProfileWind(**kwargs),ProfileWind(**kwargs)
        points=[17.3,0.,65.01,4.32,17.3]
        self.assertEqual([a.velocity(t,(0,0,0)) for t in points],
                         [b.velocity(t,(0,0,0)) for t in points])
        values=np.array(a.gusts)[:,0]
        self.assertAlmostEqual(float(values.std()),.6,delta=.05)
        self.assertAlmostEqual(float(np.corrcoef(values[:-1],values[1:])[0,1]),math.exp(-.1/2),delta=.01)


class ComponentTests(unittest.TestCase):
    def test_mass_cg_and_cylinder_inertia_follow_propellant(self):
        p=default_project(); motor=build_motor(p); model=MassModel(p,motor)
        a,b=model.at(0),model.at(motor.duration+1)
        self.assertAlmostEqual(a.mass_kg-b.mass_kg,p['motor']['propellant_mass_kg'])
        self.assertGreater(a.cg_m,b.cg_m)
        self.assertGreater(a.inertia_kg_m2,b.inertia_kg_m2)
        self.assertGreater(model.at(.5).mass_flow_kg_s,0)
        parts=p['body']['parts']; cg=b.cg_m
        expected=sum(x['mass_kg']*(x['length_m']**2/12+x['radius_m']**2/2+(x['position_m']-cg)**2) for x in parts)
        m=p['motor'];expected+=m['dry_mass_kg']*(m['length_m']**2/12+m['diameter_m']**2/8+(m['position_m']-cg)**2)
        self.assertAlmostEqual(b.inertia_kg_m2,expected,places=13)
        with self.assertRaisesRegex(ValueError,'重心'):
            MassModel(p,motor,cg_shift_m=1.).at(0)

    def test_coefficients_reuse_static_stability_and_do_not_apply_k_to_normal(self):
        p=default_project(); motor=build_motor(p)
        for mode in ('constant','geometry'):
            p['body']['drag_model']=mode
            one=Aerodynamics(p).coeffs(.2,1e6,.02)
            p['body']['drag_scale']=1.7
            two=Aerodynamics(p).coeffs(.2,1e6,.02)
            self.assertEqual(one,two)
            self.assertAlmostEqual(two.cp_m,analyze(p,motor)['cp_m'])
            self.assertAlmostEqual(two.normal_gradient,analyze(p,motor)['normal_force_gradient_rad'])

    def test_recovery_inflates_smoothly_and_crossfades_main(self):
        p=default_project()['recovery'];p.update(area_m2=.1,drag_coefficient=1.,inflation_time_s=2.)
        p['main'].update(enabled=True,area_m2=1.,drag_coefficient=1.,inflation_time_s=2.)
        r=RecoverySystem(p)
        self.assertEqual(r.cd_area_at(0,{}),0)
        self.assertAlmostEqual(r.cd_area_at(2,{'primary':1}),.05)
        self.assertAlmostEqual(r.cd_area_at(4,{'primary':1}),.1)
        self.assertAlmostEqual(r.cd_area_at(6,{'primary':1,'main':5}),.55)
        self.assertAlmostEqual(r.cd_area_at(8,{'primary':1,'main':5}),1.)
        self.assertAlmostEqual(r.chutes[0].scheduled_time(10,2,4),10.5)

    def test_eng_preserves_all_delays_and_dimensions(self):
        with tempfile.TemporaryDirectory() as directory:
            f=Path(directory)/'motor.eng'
            f.write_text('F24 24 100 3-5-7 .02 .06 Test\n0 0\n.1 25\n1 0\n')
            r=read_eng(f)[0]
            self.assertEqual(r['ejection_delays_s'],[3.,5.,7.])
            self.assertEqual(r['ejection_delay_s'],3.)
            self.assertEqual(r['diameter_m'],.024)
            self.assertEqual(r['length_m'],.1)

    def test_schema_one_migrates_only_new_fields_and_roundtrips(self):
        p=default_project();p['schema_version']=1
        for key in ('attitude','wind','montecarlo'):p.pop(key)
        for key in ('method','atol'):p['solver'].pop(key)
        for key in ('inflation_time_s','opening_coefficient','main','main_replace_drogue'):p['recovery'].pop(key)
        p['launch'].pop('variable_gravity')
        original=copy.deepcopy(p)
        with tempfile.TemporaryDirectory() as directory:
            f=Path(directory)/'old.json';f.write_text(json.dumps(p))
            new=load_project(f);validate_project(new);save_project(new,f)
            self.assertEqual(load_project(f),new)
        self.assertEqual(new['schema_version'],3)
        self.assertEqual(new['attitude']['mode'],'fixed')
        self.assertFalse(new['launch']['variable_gravity'])
        self.assertEqual(new['recovery']['inflation_time_s'],0.)
        self.assertEqual(p,original)

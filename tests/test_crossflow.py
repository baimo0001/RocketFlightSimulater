import copy
import math
import unittest
import numpy as np
from rocket.aerodynamics import Aerodynamics, ConstantDrag
from rocket.crossflow import BodyLift
from rocket.diagnostic_features import exposure_integrals
from rocket.project import default_project, validate_project, without_source_fields, ProjectError


class CrossflowTests(unittest.TestCase):
    def test_cylinder_force_and_moment_closed_form(self):
        p=default_project();body=copy.deepcopy(p['body']);body.update(nose_length_m=0.,length_m=.7)
        base=ConstantDrag(p);model=BodyLift(base,body)
        for degrees in (0,5,30,60,90,-30):
            alpha=math.radians(degrees);pressure=350.;qarea=pressure*math.pi*body['diameter_m']**2/4
            old=base.coeffs(.2,1e6,alpha);new=model.coeffs(.2,1e6,alpha)
            expected=1.1*pressure*body['diameter_m']*body['length_m']*math.sin(alpha)*abs(math.sin(alpha))
            self.assertAlmostEqual(qarea*(new.normal_gradient-old.normal_gradient)*alpha,expected,places=10)
            self.assertAlmostEqual(qarea*alpha*(new.normal_gradient*new.cp_m-old.normal_gradient*old.cp_m),expected*.35,places=10)
            self.assertEqual(new.axial,old.axial)
        self.assertEqual(model.coeffs(.3,2e6,0.),base.coeffs(.3,2e6,0.))

    def test_switch_and_legacy_migration(self):
        p=default_project();self.assertNotIsInstance(Aerodynamics(p),BodyLift)
        p['body']['crossflow_enabled']=True;validate_project(p);self.assertIsInstance(Aerodynamics(p),BodyLift)
        p['body']['crossflow_enabled']=1
        with self.assertRaises(ProjectError):validate_project(p)
        del p['body']['crossflow_enabled'];self.assertFalse(without_source_fields(p)['body']['crossflow_enabled'])

    def test_zero_angle_flight_agrees_in_both_attitude_modes(self):
        from rocket.kernel import integrate_flight
        from rocket.motor import build_motor
        for mode in ('A','B'):
            p=default_project();p['attitude']['mode']=mode;p['recovery']['delay_s']=0
            motor=build_motor(p);old=integrate_flight(p,motor,retain_samples=False)
            p['body']['crossflow_enabled']=True;new=integrate_flight(p,motor,retain_samples=False)
            for key in ('apogee_m','max_speed_m_s','flight_time_s'):
                self.assertAlmostEqual(old['summary'][key],new['summary'][key],places=9)

    def test_diagnostic_duration_crossing_and_impulse_units(self):
        angles=np.radians([0.,10.,0.]);times=np.array([0.,1.,2.])
        duration,proxy=exposure_integrals(times,angles,np.full(3,100.))
        self.assertAlmostEqual(duration,1.)
        self.assertAlmostEqual(proxy,100*math.sin(math.radians(10)))
        duration,proxy=exposure_integrals([0.,2.],[math.pi/6]*2,[200.]*2)
        self.assertEqual(duration,2.);self.assertAlmostEqual(proxy,200.)

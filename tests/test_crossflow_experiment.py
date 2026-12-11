import math
import unittest
from rocket.models import build_models
from rocket.project import default_project
from tools.crossflow_experiment import CrossflowExperiment


class CrossflowExperimentTests(unittest.TestCase):
    def test_cone_cylinder_planform_and_force_moment_balance(self):
        p=default_project();body=p['body'];base=build_models(p).aerodynamics
        model=CrossflowExperiment(base,body)
        d,length,nose=(body[k] for k in ('diameter_m','length_m','nose_length_m'))
        area=d*nose/2+d*(length-nose)
        center=(d*nose/2*2*nose/3+d*(length-nose)*(length+nose)/2)/area
        self.assertAlmostEqual(model.planform_area_m2,area,places=12)
        self.assertAlmostEqual(model.planform_cp_m,center,places=12)
        angle=math.radians(35);old=base.coeffs(.2,1e6,angle);new=model.coeffs(.2,1e6,angle)
        extra=1.1*area/(math.pi*d*d/4)*math.sin(angle)**2
        self.assertAlmostEqual(new.normal_gradient*angle-old.normal_gradient*angle,extra,places=12)
        self.assertAlmostEqual(new.normal_gradient*angle*new.cp_m,
                               old.normal_gradient*angle*old.cp_m+extra*center,places=12)
        self.assertEqual(new.axial,old.axial)
        self.assertEqual(model.coeffs(.2,1e6,0.),base.coeffs(.2,1e6,0.))
        self.assertEqual(model.normal_components(.2,1e6,angle),base.normal_components(.2,1e6,angle))

    def test_experiment_is_opt_in_and_small_angle_correction_is_quadratic(self):
        p=default_project();base=build_models(p).aerodynamics;model=CrossflowExperiment(base,p['body'])
        def increment(a):return (model.coeffs(.2,1e6,a).normal_gradient-base.coeffs(.2,1e6,a).normal_gradient)*a
        self.assertAlmostEqual(increment(2e-5)/increment(1e-5),4.,places=7)
        self.assertNotIsInstance(build_models(p).aerodynamics,CrossflowExperiment)
        fixed=CrossflowExperiment(base,p['body'],fixed_cp=True)
        self.assertAlmostEqual(fixed.coeffs(.2,1e6,.5).cp_m,base.coeffs(.2,1e6,.5).cp_m)

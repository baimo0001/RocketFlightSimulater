import math
import unittest
import numpy as np
from rocket.kernel import integrate_flight
from rocket.project import default_project,without_source_fields
from rocket.motor import build_motor


class PhysicsReview(unittest.TestCase):
    def test_defaults_and_old_models(self):
        p=default_project()
        self.assertEqual(p['attitude']['mode'],'B')
        self.assertFalse(p['body']['crossflow_enabled'])
        p['attitude']['mode']='A'
        self.assertEqual(without_source_fields(p)['attitude']['mode'],'A')

    def test_full_angle_and_local_jacobian(self):
        from rocket.attitude import AngularLoads
        model=AngularLoads(((2.,.1),(7.,.7)),1.2,.45)
        for a in np.linspace(0,math.pi,721):
            x=model.load(a,.5,.4)
            self.assertAlmostEqual(x[1],9*math.sin(a)*math.cos(a)+1.2*math.sin(a)**2)
            if abs(a-math.pi/2)<1e-9:self.assertAlmostEqual(x[0],0.)
            eps=1.e-7
            left,right=model.load(a-eps,.5,.4),model.load(a+eps,.5,.4)
            self.assertLess(np.max(np.abs(np.subtract(left,right))),3.e-6)
            r=model.tangent(a,.4,20.,.1,.2)
            self.assertAlmostEqual(r.stiffness_nm_rad,20.*(right[2]-left[2])/(2*eps),delta=1e-5)
            self.assertAlmostEqual(r.damping_nms_rad,.2)
        for a in (0.,math.pi):
            self.assertAlmostEqual(model.load(a,.5,.4)[1],0.,places=12)

    def test_phase_metrics(self):
        p=default_project()
        p['attitude']['mode']='B'
        p['wind'].update(mode='constant',speed_m_s=5.)
        result=integrate_flight(p,build_motor(p),retain_samples=False)
        s=result['summary']
        for key in ('max_q_static_margin_cal','burnout_static_margin_cal','rail_exit_static_margin_cal',
                    'free_minimum_static_margin_cal','negative_margin_exposure_cal_pa_s'):
            self.assertTrue(math.isfinite(s[key]))
        self.assertLessEqual(s['alpha_over_20_duration_s'],s['alpha_over_10_duration_s'])
        self.assertLessEqual(s['alpha_over_10_duration_s'],s['alpha_over_5_duration_s'])
        self.assertLessEqual(s['max_rotation_step_period_fraction'],.05)
        self.assertEqual(set(s['phase_metrics']),{'guide','free','recovery'})
        self.assertAlmostEqual(s['phase_metrics']['free']['max_alpha_deg'],s['max_alpha_deg'])
        self.assertGreater(s['phase_metrics']['guide']['max_alpha_deg'],s['max_alpha_deg'])

    def test_crossflow_components(self):
        from rocket.attitude import AngularLoads
        def f(mode):
            return AngularLoads(((2.,.1),(7.,.7)),1.2,.45,mode).load(.4,.5,.35)
        base=AngularLoads(((2.,.1),(7.,.7))).load(.4,.5,.35)
        self.assertAlmostEqual(f('force')[2],base[2])
        self.assertAlmostEqual(f('moment')[1],base[1])
        self.assertAlmostEqual(f('both')[1],f('force')[1])
        self.assertAlmostEqual(f('both')[2],f('moment')[2])
        self.assertNotEqual(f('static_cp')[2],f('both')[2])


    def test_reverse_flow_is_regular_in_preview(self):
        from rocket.dynamics import FlightDynamics
        from rocket.models import build_models
        p=default_project()
        p['attitude']['mode']='A'
        d=FlightDynamics(p,build_motor(p),{},build_models(p),(0,0,1),{})
        for vx in (-1.e-8,1.e-8):
            y=[0.,0.,20.,vx,0.,-5.,0.,0.,1.,0.,0.,0.]
            self.assertLess(abs(d.evaluate(8.,y)[3]),1.e-5)

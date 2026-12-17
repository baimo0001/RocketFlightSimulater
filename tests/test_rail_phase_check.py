import unittest
from copy import deepcopy
from dataclasses import replace

from rocket.dynamics import FlightDynamics
from rocket.motor import build_motor
from rocket.models import build_models
from tools.rail_study import cases
from tools.rail_descent_log import selected


class CrossflowPhaseChecks(unittest.TestCase):
    def test_body_lift_is_disconnected_after_first_deployment(self):
        e=selected()[0]
        p=deepcopy(e['project'])
        p['body']['crossflow_enabled']=True
        m=build_motor(p)
        models=build_models(p)
        reference=replace(models,aerodynamics=models.aerodynamics.base)
        events={'primary':7.}
        def dyn(model):
            return FlightDynamics(p,m,{},model,(0.,0.,1.),events)
        on,off=dyn(models),dyn(reference)
        y=(0.,0.,100.,1.,-2.,-5.,0.,0.,1.,0.,0.,0.)
        self.assertNotEqual(on.evaluate(6.95,y),off.evaluate(6.95,y))
        for t in (7.,7.1,10.):
            self.assertEqual(on.evaluate(t,y),off.evaluate(t,y))
            info=on.evaluate(t,y,False,True)
            self.assertEqual(info['normal_force_n'],0.)
            self.assertEqual(info['pitch_moment_nm'],0.)
            self.assertGreater(info['cda'],0.)

    def test_archived_power_curve_has_no_coasting_gap(self):
        entries=[r for r in cases('grid') if r['kind']=='main' and r['project']['wind']['speed_m_s']>0]
        self.assertEqual(len(entries),200)
        for e in entries:
            motor=build_motor(e['project'])
            self.assertEqual(motor.time[0],0.)
            self.assertEqual(motor.burnout_time,motor.time[-1])
            self.assertEqual(motor.thrust[0],0.)
            self.assertEqual(motor.thrust[-1],0.)
            self.assertTrue(all(motor.thrust[1:-1]>0))

    def test_log_selection_is_matched(self):
        from collections import Counter
        subset=selected()
        self.assertEqual(len(set(e['id'] for e in subset)),20)
        self.assertEqual(set(Counter(e['configuration'] for e in subset).values()),{2})
        self.assertEqual(set((e['project']['launch']['rail_length_m'],e['project']['wind']['speed_m_s'])
                             for e in subset),{(.4,8.),(6.,6.)})


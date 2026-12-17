import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np

from rocket.project import default_project,load_project,save_project,validate_project,ProjectError
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.models import build_models
from rocket.dispersion import sample_inputs
from rocket.dispersion_stats import landing_population
from rocket.dynamics import FlightDynamics
from rocket.accelerator import bind, Point
from rocket.compatibility import ReferenceLoads
from rocket.recovery23 import descent


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.p=default_project()
        self.p['attitude']['physics']='openrocket23'
        self.p['wind'].update(mode='constant',speed_m_s=3.,direction_deg=50.)
        self.p['recovery'].update(inflation_time_s=0.,delay_s=.5)
        self.motor=build_motor(self.p)

    def flight(self):
        return integrate_flight(self.p,self.motor,{'skip_risk':True},retain_samples=False)

    def test_profile_is_atomic_and_migrates(self):
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/'x.json'
            for key in ('legacy16','standard','openrocket23'):
                self.p['attitude']['physics']=key
                save_project(self.p,file)
                self.assertEqual(load_project(file)['attitude']['physics'],key)
            self.p['attitude'].pop('physics')
            file.write_text(json.dumps(self.p))
            self.assertEqual(load_project(file)['attitude']['physics'],'standard')
        self.p['attitude'].update(physics='openrocket23',mode='A')
        with self.assertRaises(ProjectError):validate_project(self.p)
        self.p['attitude'].update(physics='fake',mode='B')
        with self.assertRaises(ProjectError):validate_project(self.p)

    def test_legacy_result(self):
        from rocket.legacy16.kernel import integrate_flight as original
        self.p['attitude']['physics']='legacy16'
        expected=original(self.p,self.motor,retain_samples=False)
        current=self.flight()
        self.assertEqual(current['events'],expected['events'])
        self.assertEqual(current['east_m'],expected['east_m'])
        self.assertEqual(current['assessment']['error_risk'],'unassessed')

    def test_legacy_with_saved_measurements_replays_without_new_dense_fit(self):
        from rocket.pipeline import run_project
        self.p['attitude']['physics']='legacy16'
        baseline = self.flight()
        self.p['flight_calibration'] = {
            'record': {'samples': [{'time_s': 0.0, 'altitude_m': 0.0}],
                       'measured_apogee_time_s': 1.0},
            'project_signature': 'before-migration',
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / '有旧标定记录.json'
            save_project(self.p, path)
            record = run_project(load_project(path))
        self.assertEqual(record['flight']['events'], baseline['events'])
        self.assertEqual(record['project']['flight_calibration'], self.p['flight_calibration'])
        self.assertNotIn('calibration', record)
        self.assertTrue(any('标定' in message for message in record['warnings']))
        with self.assertRaises(ProjectError):
            run_project(self.p, observation_times=[0.0])

    def test_profile_uses_its_own_trigger_and_descent(self):
        a=self.flight()
        self.p['body']['crossflow_enabled']=True
        b=self.flight()
        self.assertEqual(a['events'],b['events'])
        events={e['event']:e for e in a['events']}
        from rocket.report import EVENT_LABELS, STATUS_LABELS
        from rocket.kernel import FlightStatus
        self.assertFalse(set(events) - EVENT_LABELS.keys())
        self.assertTrue(all(s.value in STATUS_LABELS for s in FlightStatus))
        self.assertEqual(EVENT_LABELS['recovery_trigger'], '回收计时开始')
        peak,trigger=events['apogee'],events['recovery_trigger']
        self.assertAlmostEqual(peak['altitude_m']-trigger['altitude_m'],.01,places=8)
        self.assertAlmostEqual(events['deployment']['time_s']-trigger['time_s'],.5,places=8)
        d=FlightDynamics(self.p,self.motor,{},build_models(self.p),(0.,0.,1.),{'primary':5.})
        self.assertIsInstance(d.angular,ReferenceLoads)
        self.assertTrue(d.reference_damping)
        y=[0.,0.,200.,1.,1.,-6.,0.,0.,1.,0.,0.,0.]
        derivative=d.evaluate(6.,y)
        d.scale=0.
        self.assertEqual(d.evaluate(6.,y),derivative)

    def test_recovery_dense_root(self):
        f=lambda t,y:(*y[3:6],0.,0.,-2.,0.,0.,0.,0.,0.,0.)
        state=np.array([0.,0.,9.,1.,0.,0.,0.,0.,1.,0.,0.,0.])
        r=descent(f,0.,10.,state,['landing','model_limit'],lambda:None)
        self.assertAlmostEqual(r.t[-1],3.)
        np.testing.assert_allclose(r.sol(np.array([1.,2.,3.]))[2],[8.,5.,0.],atol=1.e-10)

    def test_damping_independent_stream(self):
        c=dict(trials=1024,seed=44)
        plain=sample_inputs(c)
        mixed=sample_inputs(dict(c,damping_uncertainty=True))
        laws=[r.pop('aero_damping') for r in mixed]
        self.assertEqual(plain,mixed)
        self.assertEqual(set(laws),{'reference','linear'})
        self.assertTrue(425<laws.count('reference')<600)
        with self.assertRaises(ProjectError):sample_inputs(dict(c,damping_uncertainty=True,attitude_mode='A'))

    def test_split_region_used_for_population(self):
        rows=[dict(east_m=x,north_m=y) for x,y in np.random.default_rng(3).normal(size=(48,2))]
        ellipse=landing_population(rows,dict(risk_zones=[]))['ellipse']
        self.assertEqual((ellipse['method'],ellipse['fit_n'],ellipse['order']),('split',9,38))

    @unittest.skipIf(Point is None,'optional accelerator')
    def test_native_parity(self):
        generator=np.random.default_rng(2309)
        for model in ('standard','openrocket23'):
            self.p['attitude']['physics']=model
            for deployed in (False,True):
                d=FlightDynamics(self.p,self.motor,{},build_models(self.p),(0.,0.,1.),{'primary':0.} if deployed else {})
                f=bind(d,False)
                self.assertIsNotNone(f)
                for _ in range(40):
                    y=generator.normal(size=12)
                    y[2]*=150.
                    y[3:6]*=40.
                    t=generator.uniform(.01,6.)
                    np.testing.assert_allclose(f(t,y),d.evaluate(t,y),rtol=1.e-10,atol=1.e-10)
            with patch.dict(os.environ,{'NEBULA_PURE_PYTHON':'1'}):
                ref=self.flight()
            current=self.flight()
            self.assertEqual([e['event'] for e in ref['events']],[e['event'] for e in current['events']])
            for k in ('east_m','north_m'):self.assertAlmostEqual(ref[k],current[k],delta=.002)

import json
import math
from pathlib import Path
import unittest
import numpy as np
from rocket import dispersion
from rocket.aerodynamics import aerodynamic_curve
from rocket.atmosphere import dynamic_viscosity
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.models import build_models
from rocket.project import default_project
from rocket.pipeline import run_project
from rocket.report import summary_text


class DeterministicReview(unittest.TestCase):
    def test_interim_notices(self):
        p=default_project()
        p['attitude']['mode']='A'
        p['body']['drag_scale_std']=0.
        report=summary_text(run_project(p))
        self.assertNotIn('召回率',report)
        for label in ('A 档落点不可靠','模型敏感度','未评估','σ_k 不可用'):
            self.assertIn(label, report)

    def test_zero_guide_ascent(self):
        data=Path(__file__).resolve().parents[1]/'validation/rules_v2/training_inputs.json'
        cases=[r for r in json.loads(data.read_text())['rows'] if not r['project']['launch']['rail_length_m']]
        self.assertEqual(len(cases),6)
        for r in cases:
            with self.subTest(case=r['id']):
                p=r['project']
                p['attitude']['mode']='A'
                f=integrate_flight(p,build_motor(p),retain_samples=False)
                self.assertEqual(f['status'],'landed')
                ts=[e['time_s'] for e in f['events']]
                self.assertEqual(ts,sorted(ts))
                events={e['event']:e['time_s'] for e in f['events']}
                self.assertLess(events['liftoff'],events['apogee'])
                self.assertLess(events['apogee'],events['landing'])
                for key in ('apogee_m','flight_time_s'):
                    ratio=f['summary'][key]/r['reference'][key]
                    self.assertTrue(.4<ratio<2.5,(key,ratio))

    def test_altitude_scheduled_and_late(self):
        for primary in (True,False):
            results=[]
            for delay in (0.,2.,120.):
                p=default_project()
                chute=p['recovery'] if primary else p['recovery']['main']
                if not primary:chute['enabled']=True
                chute.update(mode='altitude',deploy_altitude_m=170. if primary else 30.,delay_s=delay)
                f=integrate_flight(p,build_motor(p),retain_samples=False)
                key=('' if primary else 'main_')+'deployment_time_s'
                results.append(f['summary'][key])
            self.assertAlmostEqual(results[1]-results[0],2.,places=8)
            self.assertIsNone(results[2])
            self.assertIn('部署晚于落地',''.join(f['warnings']))

    def test_preview_air(self):
        rng=np.random.default_rng(5)
        for z,pressure,dt,mach in [(0.,90000.,10.,.3)]+[tuple(x) for x in rng.uniform(
                [0,65000,-12,.01],[2500,103000,12,.85],(30,4))]:
            p=default_project()
            p['body'].update(drag_model='geometry',surface_roughness_m=0.)
            p['launch'].update(altitude_m=z,ground_pressure_pa=pressure,temperature_offset_k=dt)
            a=build_models(p)
            air=a.atmosphere.at(z)
            speed=mach*air.sound_speed
            re=air.density*speed*p['body']['length_m']/dynamic_viscosity(air.temperature)
            preview=aerodynamic_curve(p,max_mach=mach*2,points=3)[1]
            self.assertEqual(preview['reynolds'],re)
            self.assertEqual(preview['cd_model'],a.aerodynamics.coeffs(mach,re,0.).axial)

    def test_overrides_are_local_and_order_independent(self):
        params={r['name']:r for r in dispersion.parameter_preset(default_project())}
        def sample(*args):return dispersion.sample_inputs(dict(trials=32,parameters=list(args)))
        old=sample()
        extra=sample(params['cd_factor'])
        for x,y in zip(old,extra):
            for k in x.keys()-{'cd_factor'}:self.assertEqual(x[k],y[k],k)
        a,b=params['mass_factor'],params['cd_factor']
        self.assertEqual(sample(a,b),sample(b,a))
        self.assertEqual([r['cd_factor'] for r in sample(a,b)],[r['cd_factor'] for r in extra])
        self.assertEqual({r['mass_factor'] for r in sample(dict(a,sigma=0))},{1.})

    def test_convergence_window_arbitrary_interval(self):
        for k in (10,23,50,93,109,1000):
            history=[dict(trials=i*k,area_m2=10.,all_area_m2=12.,valid_fraction=1.,valid=i*k)
                     for i in range(1,120)]
            for w in (50,100,499,500,525,1000,10000):
                cfg=dispersion.validate_config(dict(convergence_window=w,convergence_check_every=k))
                answer=dispersion.convergence_window(history,cfg)
                expected=[v for v in history if v['trials']<=history[-1]['trials']-w]
                self.assertEqual(answer[0] if answer else None,expected[-1] if expected else None)
                if w==525 and k==50:
                    self.assertTrue(dispersion.convergence_reached(history[:22],cfg))
                    self.assertFalse(dispersion.convergence_reached(history[:19],cfg))

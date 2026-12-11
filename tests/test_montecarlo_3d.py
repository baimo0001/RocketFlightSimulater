from concurrent.futures import Future
import copy
import unittest
from unittest.mock import patch
from rocket import dispersion
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.project import default_project


class MonteCarlo3DTests(unittest.TestCase):
    def test_zero_sigmas_match_deterministic_and_seed_replay_across_workers(self):
        p=default_project();p['wind'].update(mode='power',speed_m_s=3.,direction_deg=270.)
        p['attitude']['mode']=dispersion.default_config()['attitude_mode']
        config=dict(trials=3,workers=1,parameters=dispersion.parameter_preset(p,'zero'))
        one=dispersion.run_dispersion(p,config)
        two=dispersion.run_dispersion(p,{**config,'workers':2})
        expected=integrate_flight(p,build_motor(p),retain_samples=False)
        self.assertEqual(one['trials'],two['trials'])
        for row in one['trials']:
            self.assertEqual(row['east_m'],expected['east_m'])
            self.assertEqual(row['north_m'],expected['north_m'])
            for key in ('apogee_m','landing_speed_m_s','landing_energy_j','rail_exit_speed_m_s'):
                self.assertEqual(row[key],expected['summary'][key])

    def test_parameters_have_independent_gust_substreams_and_persist(self):
        p=default_project();p['wind']['gust_enabled']=True
        c=dispersion.validate_config(dict(trials=5,parameters=dispersion.parameter_preset(p)))
        a=dispersion.sample_inputs(c);b=dispersion.sample_inputs({**c,'workers':2,'trials':3})
        self.assertEqual(a[:3],b)
        self.assertEqual(len({x['gust_seed'] for x in a}),5)
        self.assertTrue(all(x['gust_sigma_m_s']>=0 for x in a))
        self.assertTrue(all(x['cd_factor']>0 and 'cg_shift_m' in x for x in a))
        p['montecarlo']={**c,'trials':1,'workers':1}
        result=dispersion.run_dispersion(p)
        self.assertEqual(result['config'],p['montecarlo'])

    def test_ellipse_stops_only_on_a_deterministic_complete_prefix(self):
        class ReadyPool:
            def __init__(self,**kwargs):pass
            def submit(self,function,index,inputs):
                f=Future();f.set_result(dict(index=index,inputs=inputs,valid=True,status='landed',
                    east_m=0.,north_m=0.,apogee_m=100.,deployment_altitude_m=90.,flight_time_s=20.,
                    max_mach=.2,error=None,warnings=[]));return f
            def shutdown(self,**kwargs):pass
        with patch.object(dispersion,'ProcessPoolExecutor',ReadyPool):
            one=dispersion.run_dispersion(default_project(),dict(trials=300,workers=1,auto_stop=True,
                convergence_min_trials=100,convergence_window=50,convergence_check_every=10))
            two=dispersion.run_dispersion(default_project(),{**one['config'],'workers':3})
        self.assertTrue(one['converged'])
        self.assertFalse(one['cancelled'])
        self.assertEqual(one['completed'],100)
        self.assertEqual(one['trials'],two['trials'])
        self.assertEqual(one['convergence'],two['convergence'])

    def test_invalid_parameter_tables_are_rejected(self):
        for edit in (dict(name='misspelled'),dict(sigma=-1),dict(lower=None),dict(mean=-1)):
            table=dispersion.parameter_preset(default_project());table[0].update(edit)
            with self.subTest(edit=edit),self.assertRaises(ValueError):
                dispersion.validate_config(dict(parameters=table))

    def test_stable_screened_ellipse_cannot_hide_growing_flagged_population(self):
        class GrowingPool:
            def __init__(self,**kwargs):pass
            def submit(self,function,index,inputs):
                f=Future();flagged=index%4==0
                f.set_result(dict(index=index,inputs=inputs,valid=not flagged,status='landed',
                    east_m=float(index) if flagged else 0.,north_m=float(index*(-1 if index%8 else 1)) if flagged else 0.,
                    apogee_m=100.,deployment_altitude_m=90.,flight_time_s=20.,max_mach=.2,error=None,warnings=[]))
                return f
            def shutdown(self,**kwargs):pass
        with patch.object(dispersion,'ProcessPoolExecutor',GrowingPool):
            result=dispersion.run_dispersion(default_project(),dict(trials=200,workers=2,auto_stop=True,
                convergence_min_trials=100,convergence_window=50,convergence_check_every=10))
        self.assertFalse(result['converged'])
        self.assertEqual(result['completed'],200)
        self.assertEqual(result['summary']['ellipse']['rank'],0)
        self.assertGreater(result['convergence'][-1]['all_area_m2'],result['convergence'][-2]['all_area_m2'])

"""Model comparisons are descriptions, never probability estimates or exclusion rules."""
from copy import deepcopy
from pathlib import Path
import json
import threading
import unittest
from unittest.mock import patch

from rocket.model_sensitivity import pair, evaluate, annotate, summary_lines
from rocket.dispersion import default_config, validate_config, sample_inputs
from rocket.project import default_project, ProjectError
from rocket.pipeline import run_project
from rocket.report import summary_text


def flight(h=100., x=0., y=0.):
    return dict(status='landed',summary=dict(apogee_m=h),east_m=x,north_m=y)


class SensitivityTests(unittest.TestCase):
    def test_exact_thresholds_are_not_alarms(self):
        result=pair(flight(),flight(105.,3.,4.))
        self.assertFalse(result['height_warning'] or result['position_warning'])
        self.assertEqual(result['limit_m'],5.)
        self.assertTrue(pair(flight(),flight(105.01,3.,4.01))['position_warning'])
        self.assertTrue(pair(flight(),flight(105.01))['height_warning'])
        self.assertFalse(pair(flight(x=100),flight(x=100,y=10))['position_warning'])
        self.assertTrue(pair(flight(x=100),flight(x=100,y=10.1))['position_warning'])
        self.assertIsNone(pair(flight(),None))
        self.assertIsNone(pair(flight(),flight(float('nan'))))

    def test_fixed_environment_and_swapped_model(self):
        p=default_project()
        env={'gust_seed':72,'wind_north_m_s':2.,'aero_damping':'reference'}
        base=deepcopy((p,env))
        seen=[]
        def other(project,motor,settings,**kwargs):
            self.assertEqual(settings['gust_seed'],72)
            self.assertTrue(settings['skip_risk'])
            seen.append((project['attitude']['physics'],settings.get('aero_damping')))
            return flight(x=2. if seen[-1][0]=='standard' else 20.)
        with patch('rocket.model_sensitivity.integrate_flight',other):
            result=evaluate(p,object(),env,flight(x=3.))
        self.assertEqual(seen,[('standard',None),('openrocket23',None)])
        self.assertEqual(result['profile']['distance_m'],18.)
        self.assertEqual(result['damping']['distance_m'],1.)
        self.assertEqual((p,env),base)
        p['attitude']['physics']='openrocket23'
        seen.clear()
        with patch('rocket.model_sensitivity.integrate_flight',other):
            result=evaluate(p,object(),{'gust_seed':72},flight(x=20.))
        self.assertEqual(seen,[('standard',None),('openrocket23','linear')])
        self.assertEqual(result['profile']['distance_m'],18.)

    def test_failed_pair_does_not_exclude_an_observation(self):
        p=default_project()
        payload=run_project(p,compare_models=False)
        f=payload['flight']
        original=f['assessment']
        saved={k:deepcopy(original[k]) for k in ('model_valid','safety_pass','scope_flags',
                                                   'calibration_state','numerical_valid','launch_flags')}
        a=annotate(f,dict(profile=pair(flight(),flight()),damping=None))['assessment']
        self.assertEqual(a['model_sensitivity'],'unassessed')
        self.assertEqual(a['error_flags'],[])
        warning=annotate(f,dict(profile=pair(flight(),flight(120)),damping=None))['assessment']
        self.assertEqual(warning['model_sensitivity'],'high')
        self.assertEqual(warning['error_flags'],['sensitivity_profile_height'])
        self.assertEqual(saved,{k:warning[k] for k in saved})
        self.assertFalse(any(r['severity']=='fail' for r in warning['rules'] if r['category']=='model_sensitivity'))
        text=summary_text(payload)
        self.assertIn('模型敏感度 · 提示',text)
        self.assertNotIn('召回率',text)
        self.assertNotIn('二维落点差异概率',text)
        self.assertNotIn('误差预警',text)

    def test_random_inputs_unchanged_when_comparison_enabled(self):
        a=validate_config(dict(trials=25,damping_uncertainty=True))
        b=validate_config(dict(a,compare_models=True))
        self.assertEqual(sample_inputs(a),sample_inputs(b))
        for bad in (dict(compare_models=1),dict(compare_models=True,attitude_mode='A')):
            with self.assertRaises(ProjectError):
                validate_config(bad)

    def test_cancel_propagates(self):
        cancel=threading.Event()
        cancel.set()
        with patch('rocket.model_sensitivity.integrate_flight',side_effect=ProjectError('cancelled')):
            with self.assertRaises(ProjectError):
                evaluate(default_project(),object(),{},flight(),cancel)

    def test_cancel_around_lsoda_never_enters_fortran_callback(self):
        from rocket.cancellable import integrate_flight
        p = default_project()
        p['solver']['method'] = 'LSODA'
        cancel = threading.Event()
        with patch('rocket.kernel.integrate_flight',side_effect=lambda *a,**kw:cancel.set()) as kernel:
            with self.assertRaises(ProjectError):
                integrate_flight(p,object(),cancel=cancel)
            self.assertIsNone(kernel.call_args.kwargs['cancel'])
            with self.assertRaises(ProjectError):
                integrate_flight(p,object(),cancel=cancel)
            self.assertEqual(kernel.call_count,1)

    def test_preview_has_no_side_effects(self):
        from rocket.curve_preview import quick_curve
        p=default_project()
        copy=deepcopy(p)
        sample=dict(status='landed',summary={'flight_time_s':1.},events=[],observed_heights_m=[0.,1.,0.])
        with patch('rocket.curve_preview.integrate_flight',return_value=sample) as integrate:
            self.assertEqual(quick_curve(p,threading.Event()),[(0.,0.),(.5,1.),(1.,0.)])
            request=integrate.call_args.args[0]
            self.assertEqual(request['attitude']['mode'],'B')
            self.assertGreater(request['solver']['max_step_s'],p['solver']['max_step_s'])
            self.assertEqual(p,copy)
        p['attitude']['physics']='legacy16'
        self.assertIsNone(quick_curve(p,threading.Event()))

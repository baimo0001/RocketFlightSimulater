import copy
import json
import math
import unittest
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.validity import assess, flight_lines
from tools.validate_3d import wind_project


class ValidityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project=wind_project(2.,8.);cls.project['attitude']['mode']='B'
        cls.flight=integrate_flight(cls.project,build_motor(cls.project))

    def test_short_rail_exit_matches_vector_geometry_and_retained_samples(self):
        f=self.flight;s=f['summary'];assessment=f['assessment']
        self.assertAlmostEqual(s['rail_exit_alpha_deg'],math.degrees(math.atan2(8.,s['rail_exit_speed_m_s'])),places=8)
        self.assertAlmostEqual(s['rail_exit_wind_speed_ratio'],8./s['rail_exit_speed_m_s'])
        self.assertTrue(assessment['model_valid'])
        self.assertIn('error_landing_label',assessment['error_flags'])
        self.assertIn('rail_speed_warning',assessment['launch_flags'])
        self.assertNotIn('mach',assessment['model_flags'])
        p=copy.deepcopy(self.project);p['solver']['output_step_s']=100.
        coarse=integrate_flight(p,build_motor(p),retain_samples=False)
        self.assertEqual(coarse['summary'],s)
        self.assertEqual(coarse['assessment'],assessment)
        json.dumps(coarse,allow_nan=False)

    def test_preflight_and_A_mode_preserve_locked_rail_exit_angle(self):
        p=copy.deepcopy(self.project);p['attitude']['mode']='A';m=build_motor(p)
        preflight=integrate_flight(p,m,retain_samples=False,stop_at_rail_exit=True)
        full=integrate_flight(p,m,retain_samples=False)
        self.assertEqual(preflight['status'],'rail_exit')
        self.assertIsNone(preflight['summary']['max_alpha_deg'])
        self.assertEqual(preflight['summary']['rail_exit_alpha_deg'],full['summary']['rail_exit_alpha_deg'])
        self.assertGreater(full['summary']['rail_exit_alpha_deg'],30.)
        self.assertGreaterEqual(full['summary']['max_alpha_deg'],full['summary']['rail_exit_alpha_deg']-1e-6)
        self.assertIn('error_rules_attitude_unassessed',full['assessment']['scope_flags'])
        self.assertEqual(full['assessment']['error_flags'],[])
        self.assertIn('简化模式','\n'.join(flight_lines(full['summary'],full['assessment'])))

    def test_no_exit_and_zero_length_rail_do_not_produce_infinite_ratios(self):
        p=copy.deepcopy(self.project);p['motor']['curve']=[[0,0],[1,.1],[2,0]]
        f=integrate_flight(p,build_motor(p),retain_samples=False)
        self.assertIsNone(f['summary']['rail_exit_alpha_deg'])
        self.assertIsNone(f['summary']['max_alpha_deg'])
        self.assertIn('no_rail_exit',f['assessment']['model_flags'])
        p=copy.deepcopy(self.project);p['launch']['rail_length_m']=0.
        f=integrate_flight(p,build_motor(p),retain_samples=False,stop_at_rail_exit=True)
        self.assertEqual(f['summary']['rail_exit_speed_m_s'],0.)
        self.assertIsNone(f['summary']['rail_exit_wind_speed_ratio'])
        self.assertAlmostEqual(f['summary']['rail_exit_alpha_deg'],90.)
        self.assertIn('rail_speed_warning',f['assessment']['launch_flags'])
        json.dumps(f,allow_nan=False)

    def test_thresholds_distinguish_model_extrapolation_from_launch_caution(self):
        s=dict(rail_exit_speed_m_s=15.,rail_exit_alpha_deg=10.,max_alpha_deg=10.,max_mach=.799999,
               minimum_static_margin_cal=1.,rail_exit_static_margin_cal=1.5,rail_exit_wind_speed_ratio=.2)
        good=assess(s,'landed','B');self.assertTrue(good['model_valid']);self.assertEqual(good['launch_flags'],[])
        for key,value,flag,kind in [
                ('max_mach',.8,'mach_failure','scope_flags'),
                ('alpha_over_10_duration_s',.01,'small_angle_scope','scope_flags'),
                ('minimum_static_margin_cal',0.,'nonpositive_static_margin','launch_flags'),
                ('rail_exit_speed_m_s',14.9,'rail_speed_warning','launch_flags'),
                ('rail_exit_static_margin_cal',.99,'static_margin_failure','launch_flags')]:
            with self.subTest(key=key):
                assessment=assess({**s,key:value},'landed','B')
                self.assertIn(flag,assessment[kind])
                self.assertEqual(assessment['error_flags'],[])
                self.assertTrue(assessment['model_valid'])
                self.assertIn('适用范围' if kind=='scope_flags' else '安全','\n'.join(flight_lines({**s,key:value},assessment)))

    def test_report_counts_excluded_samples_and_keeps_diagnostic_landings(self):
        from rocket.dispersion import default_config
        from rocket.dispersion_stats import summarize_trials
        from rocket.dispersion_report import _summary_html, make_figure
        f=self.flight
        row=dict(index=1,valid=False,status=f['status'],east_m=f['east_m'],north_m=f['north_m'],
                 error=None,assessment=assess(f['summary'],f['status'],'B',altitude_exceeded=True,project=self.project),inputs={},**f['summary'])
        config=default_config();config['trials']=1
        summary=summarize_trials([row],config)
        result=dict(trials=[row],summary=summary,config=config,requested=1,completed=1,cancelled=False)
        self.assertEqual(summary['counts']['invalid_model'],1)
        self.assertIsNone(summary['ellipse'])
        self.assertEqual(summary['validity']['model_flags']['altitude_range_exceeded'],1)
        self.assertEqual(summary['validity']['ranges']['rail_exit_alpha_deg']['count'],1)
        self.assertIn('离轨攻角',_summary_html(result))
        figure=make_figure(result,'dispersion_scatter')
        self.assertTrue(any('模型越界诊断落点' in item.get_label() for item in figure.axes[0].collections))

    def test_delayed_recovery_angle_is_flagged_even_at_low_dynamic_pressure(self):
        p=wind_project(2.,0.);p['attitude']['mode']='B'
        f=integrate_flight(p,build_motor(p),retain_samples=False)
        self.assertAlmostEqual(f['summary']['max_alpha_deg'],180.)
        self.assertLess(f['summary']['max_alpha_dynamic_pressure_pa'],20.)
        self.assertIn('small_angle_scope',f['assessment']['scope_flags'])
        self.assertTrue(f['assessment']['model_valid'])
        # Opening at apogee removes the pre-inflation reverse-flow interval.
        p['recovery']['delay_s']=0.
        f=integrate_flight(p,build_motor(p),retain_samples=False)
        self.assertLess(f['summary']['max_alpha_deg'],1e-5)
        self.assertTrue(f['assessment']['model_valid'])


if __name__=='__main__':unittest.main()

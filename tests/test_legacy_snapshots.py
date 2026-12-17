"""Frozen outputs captured from unmodified v1.3.0, before the kernel refactor."""
import json
from pathlib import Path
import unittest
from rocket.pipeline import run_project
from rocket.project import default_project

FIXTURES = Path(__file__).parent/'fixtures'


class LegacySnapshotTests(unittest.TestCase):
    def test_sixteen_cases_and_both_integrator_settings_preserve_results(self):
        snapshot=json.loads((FIXTURES/'legacy_v1_3_0_matrix.json').read_text())
        self.assertEqual(len(snapshot['cases']),16)
        for case in snapshot['cases']:
            for project_key, expected_key in [('project','expected'),('fine_project','fine_expected')]:
                with self.subTest(case=case['name'],settings=project_key):
                    project=case[project_key]
                    if case['name']=='下降30m开伞':
                        # v1.3 ignored the stored 0.5 s. Replay its actual zero-delay law.
                        self.assertEqual(project['recovery']['delay_s'],.5)
                        project={**project,'recovery':dict(project['recovery'],delay_s=0.)}
                    result=run_project(project)
                    expected=case[expected_key]
                    flight=result['flight']
                    self.assertEqual(flight['status'],expected['status'])
                    self.assertEqual([e['event'] for e in flight['events']], [e['event'] for e in expected['events']])
                    for key,value in expected['summary'].items():
                        if value is None:
                            self.assertIsNone(flight['summary'][key])
                        else:
                            self.assertAlmostEqual(flight['summary'][key],value,delta=max(5e-5,abs(value)*1e-4))
                    for actual,event in zip(flight['events'],expected['events']):
                        for key in ('time_s','altitude_m','velocity_m_s'):
                            self.assertAlmostEqual(actual[key],event[key],delta=max(1e-4,abs(event[key])*1e-4))
                    for key in ('total_impulse_ns','propellant_mass_kg','burnout_time_s'):
                        self.assertAlmostEqual(result['motor'][key],expected['motor'][key],places=9)

    def test_six_matched_cd_openrocket_baselines_remain_within_point_one_percent(self):
        from verify_openrocket import scenarios
        snapshot=json.loads((FIXTURES/'openrocket_23_09_six_cases.json').read_text())
        refs={row['case']:row for row in snapshot['summary'] if row['mode']=='matched_constant_cd'}
        self.assertEqual(len(refs),6)
        for name,p in scenarios():
            with self.subTest(case=name):
                summary=run_project(p)['flight']['summary']
                ref=refs[name]
                self.assertLess(abs(summary['apogee_m']/ref['openrocket_apogee_m']-1),.001)
                self.assertLess(abs(summary['max_speed_m_s']/ref['openrocket_max_ascent_speed_m_s']-1),.001)

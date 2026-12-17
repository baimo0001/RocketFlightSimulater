import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class PublicExampleTests(unittest.TestCase):
    def test_raw_and_standard_public_csv_give_the_same_thrust_input(self):
        from rocket.motor import read_curve
        from rocket.thrust_import import read_hx711_curve
        data=Path(__file__).resolve().parents[1]/'examples/end_to_end'
        standard=read_curve(data/'thrust_si.csv')
        imported=read_hx711_curve(data/'hx711_synthetic.csv',segment='1',zero_force_n=.25,threshold_n=.1)['curve']
        self.assertEqual(len(standard),len(imported))
        for a,b in zip(standard,imported):
            self.assertAlmostEqual(a[0],b[0],places=10)
            self.assertAlmostEqual(a[1],b[1],places=7)

    def test_checked_in_csv_import_calibration_and_spawn_dispersion_complete(self):
        from tools.run_example import STEP_TIMEOUT_S
        # Calibration, ordinary dispersion and diagnostic dispersion run in sequence.
        # Let the inner watchdog report the stage that actually timed out.
        suite_timeout_s=3*STEP_TIMEOUT_S+30
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            result=subprocess.run([sys.executable,'-m','tools.run_example','--output',directory,
                                   '--trials','8','--workers','2','--with-diagnostic'],cwd=root,capture_output=True,text=True,timeout=suite_timeout_s)
            self.assertEqual(result.returncode,0,result.stderr+'\n'+result.stdout)
            output=Path(directory);summary=json.loads((output/'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['data_kind'],'synthetic')
            self.assertLess(summary['k_absolute_difference'],.01)
            self.assertEqual(summary['numerical_landings'],8)
            self.assertGreaterEqual(summary['valid_landings']/8,.8)
            self.assertEqual(summary['model_sensitivity']['unassessed'],0)
            self.assertEqual(summary['sensitivity_notices'],summary['model_sensitivity']['high'])
            self.assertEqual(sum(summary['model_sensitivity'].values()),8)
            self.assertGreaterEqual(summary['valid_ellipse_coverage_all_landings'],.95)
            self.assertEqual(summary['valid_landings']+summary['diagnostic_landings'],8)
            self.assertEqual(summary['diagnostic_case']['numerical_landings'],8)
            self.assertEqual(summary['diagnostic_case']['invalid_model'],0)
            self.assertEqual(summary['diagnostic_case']['warned'],8)
            self.assertEqual(summary['diagnostic_case']['valid_landings'],8)
            self.assertGreater(summary['raw_thrust_points'],300)
            self.assertTrue((output/summary['overlay']).is_file())
            self.assertTrue((output/summary['dispersion_report']).is_file())
            fitted=json.loads((output/'calibration/project.json').read_text(encoding='utf-8'))
            dispersion=json.loads((output/'dispersion/result.json').read_text(encoding='utf-8'))
            self.assertEqual(dispersion['summary']['validity']['assessed'],8)
            self.assertIsNotNone(dispersion['summary']['ellipse'])
            self.assertEqual(dispersion['summary']['all_landings']['count'],8)
            self.assertTrue(all(r['rail_exit_speed_m_s']>15 and r['max_alpha_deg']<10 for r in dispersion['trials']))
            self.assertEqual(dispersion['project']['body']['drag_scale'],fitted['body']['drag_scale'])

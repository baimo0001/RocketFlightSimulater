from pathlib import Path
import tempfile
import unittest
from rocket.thrust_import import read_hx711_curve
from rocket.motor import read_curve,build_motor
from rocket.project import default_project,ProjectError


class ThrustImportTests(unittest.TestCase):
    def test_hx711_time_units_tare_and_impulse_are_not_rescaled(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'HX711.csv'
            path.write_text('elapsed_ms,raw_counts,net_counts,force_N,segment\n1000,1,0,1,0\n1100,1,0,11,0\n1200,1,0,1,0\n',encoding='utf-8-sig')
            imported=read_hx711_curve(path,zero_force_n=1)
            self.assertEqual(imported['curve'],[[0.,0.],[.10000000000000009,10.],[.19999999999999996,0.]])
            p=default_project();p['motor']['curve']=imported['curve']
            self.assertAlmostEqual(build_motor(p).total_impulse_ns,1.)
            self.assertEqual(imported['measurement']['raw_samples'][1],[1.1,11.])

    def test_multiple_segments_need_a_choice_and_force_counts_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'multi.csv'
            path.write_text('elapsed_ms,force_N,segment\n0,0,0\n100,10,0\n200,0,0\n0,0,1\n100,20,1\n200,0,1\n')
            with self.assertRaises(ProjectError):
                read_curve(path)
            selected=read_hx711_curve(path,segment=1)
            self.assertEqual(selected['curve'][1][1],20.)
            with self.assertRaises(ProjectError):
                read_hx711_curve(path,segment=0,force_column='raw_counts')

    def test_active_burn_cannot_be_silently_truncated(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'burn.csv'
            path.write_text('elapsed_ms,force_N\n0,10\n100,15\n200,0\n')
            with self.assertRaises(ProjectError):
                read_hx711_curve(path)

    def test_standard_csv_remains_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'curve.csv'
            path.write_text('time_s,thrust_n\n0,0\n1,10\n2,0\n')
            self.assertEqual(read_curve(path),[[0.,0.],[1.,10.],[2.,0.]])

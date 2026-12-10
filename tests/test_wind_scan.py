import copy
import json
import threading
import unittest
from unittest.mock import patch
from rocket.project import default_project, ProjectError
from rocket.wind_scan import scan_wind, monotonicity


class WindScanTests(unittest.TestCase):
    def test_parallel_matches_serial_and_forces_validated_attitude(self):
        p=default_project();p['recovery']['delay_s']=0.;original=copy.deepcopy(p)
        serial=scan_wind(p,2.,1.,.1,workers=1)
        parallel=scan_wind(p,2.,1.,.1,workers=2)
        self.assertEqual(serial['rows'],parallel['rows'])
        self.assertEqual(serial['refinements'],parallel['refinements'])
        self.assertEqual(serial['settings']['attitude_mode'],'B')
        self.assertEqual(p,original)
        json.dumps(parallel,allow_nan=False)

    def test_first_failure_bisection_and_nonmonotonic_detection(self):
        def flight(project,motor,speed,cancel=None):
            return dict(wind_m_s=speed,passed=speed<3.23,apogee_m=100.-speed,distance_m=10.*speed,max_alpha_deg=speed)
        with patch('rocket.wind_scan._flight',side_effect=flight):
            result=scan_wind(default_project(),8.,2.,.01,workers=1)
        low,high=result['first_failure_bracket_m_s']
        self.assertLess(low,3.23);self.assertGreaterEqual(high,3.23)
        self.assertLessEqual(high-low,.01)
        self.assertEqual(result['recommended_max_wind_m_s'],low)
        self.assertTrue(result['monotonicity']['apogee_m']['decreasing'])
        self.assertTrue(result['monotonicity']['distance_m']['increasing'])
        self.assertFalse(monotonicity([{'passed':True},{'passed':False},{'passed':True}])['pass_sequence'])

    def test_zero_failure_and_all_pass_do_not_invent_an_unscanned_limit(self):
        for passed,limit in [(False,None),(True,4.)]:
            with patch('rocket.wind_scan._flight',side_effect=lambda p,m,s,cancel=None:dict(wind_m_s=s,passed=passed)):
                result=scan_wind(default_project(),4.,1.,.1,workers=1)
            self.assertEqual(result['recommended_max_wind_m_s'],limit)
            self.assertIsNone(result['first_failure_bracket_m_s'])

    def test_cancellation_and_invalid_settings(self):
        stop=threading.Event()
        def progress(done,total):stop.set()
        with self.assertRaisesRegex(ProjectError,'取消'):
            scan_wind(default_project(),15.,1.,.1,workers=2,cancel=stop,progress=progress)
        for options in [dict(upper_m_s=float('nan')),dict(step_m_s=0),dict(workers=True),dict(tolerance_m_s=2.)]:
            with self.assertRaises(ProjectError):scan_wind(default_project(),**options)


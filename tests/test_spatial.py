import importlib.util
import math
import threading
import unittest

from rocket.project import default_project, ProjectError
from rocket.motor import build_motor
from rocket.flight import simulate


class SpatialTests(unittest.TestCase):
    def solve(self, p, **changes):
        self.assertIsNotNone(importlib.util.find_spec('rocket.spatial'),
                             'Spatial model for civilian model-rocket recovery is missing')
        from rocket.spatial import simulate_spatial
        environment = dict(wind_east_m_s=0., wind_north_m_s=0., thrust_factor=1.,
                           mass_factor=1., density_factor=1., tilt_east_deg=0., tilt_north_deg=0.)
        environment.update(changes)
        return simulate_spatial(p, build_motor(p), environment)

    def test_vertical_recovery_reference_matches_existing_solver(self):
        p = default_project()
        baseline = simulate(p, build_motor(p))
        result = self.solve(p)
        self.assertEqual(result['status'], baseline['status'])
        self.assertAlmostEqual(result['east_m'], 0, places=9)
        self.assertAlmostEqual(result['north_m'], 0, places=9)
        for key in ('apogee_m', 'deployment_altitude_m', 'flight_time_s', 'rail_exit_speed_m_s'):
            self.assertAlmostEqual(result[key], baseline['summary'][key], delta=.015)

    def test_wind_drift_rotates_with_wind_and_tilt(self):
        p = default_project()
        east = self.solve(p, wind_east_m_s=3)
        north = self.solve(p, wind_north_m_s=3)
        self.assertGreater(east['east_m'], 30)
        self.assertAlmostEqual(east['north_m'], 0, places=7)
        self.assertAlmostEqual(north['north_m'], east['east_m'], places=5)
        self.assertAlmostEqual(north['east_m'], 0, places=7)
        tilt = self.solve(p, tilt_east_deg=2)
        self.assertGreater(tilt['east_m'], 0)
        self.assertAlmostEqual(tilt['north_m'], 0, places=7)

    def test_deployment_modes_and_recovery_absence(self):
        p = default_project()
        p['recovery'].update(mode='altitude', deploy_altitude_m=80, delay_s=0.)
        result = self.solve(p)
        self.assertAlmostEqual(result['deployment_altitude_m'], 80, places=5)
        p['recovery']['mode'] = 'none'
        result = self.solve(p)
        self.assertEqual(result['status'], 'landed')
        self.assertIsNone(result['deployment_altitude_m'])

    def test_non_launch_and_unfinished_flights_have_no_landing(self):
        p = default_project()
        p['motor']['curve'] = [[0, 0], [.05, .1], [1, .1], [1.5, 0]]
        result = self.solve(p)
        self.assertEqual(result['status'], 'no_liftoff')
        self.assertIsNone(result['east_m'])
        p = default_project()
        p['solver']['max_time_s'] = .2
        result = self.solve(p)
        self.assertNotEqual(result['status'], 'landed')
        self.assertIsNone(result['north_m'])

    def test_two_step_sizes_converge_for_model_recovery(self):
        p = default_project()
        coarse = self.solve(p, wind_east_m_s=4, tilt_north_deg=1)
        p['solver']['max_step_s'] /= 2
        fine = self.solve(p, wind_east_m_s=4, tilt_north_deg=1)
        self.assertLess(math.hypot(coarse['east_m']-fine['east_m'],
                                   coarse['north_m']-fine['north_m']), .05)
        self.assertAlmostEqual(coarse['apogee_m'], fine['apogee_m'], delta=.02)

    def test_mass_thrust_density_variations_affect_recovery_trajectory(self):
        p = default_project()
        base = self.solve(p)
        self.assertLess(self.solve(p, mass_factor=1.1)['apogee_m'], base['apogee_m'])
        self.assertGreater(self.solve(p, thrust_factor=1.1)['apogee_m'], base['apogee_m'])
        self.assertLess(self.solve(p, density_factor=1.2)['apogee_m'], base['apogee_m'])

    def test_cancelled_work_does_not_continue(self):
        self.assertIsNotNone(importlib.util.find_spec('rocket.spatial'), 'Spatial recovery module missing')
        from rocket.spatial import simulate_spatial
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaisesRegex(ProjectError, '取消'):
            simulate_spatial(default_project(), build_motor(default_project()), {}, cancelled)


if __name__ == '__main__':
    unittest.main()

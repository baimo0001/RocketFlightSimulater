import copy
import importlib.util
import json
import threading
import unittest
from concurrent.futures import Future
from unittest.mock import patch

from rocket.project import ProjectError, default_project


class DispersionTests(unittest.TestCase):
    def api(self):
        self.assertIsNotNone(importlib.util.find_spec('rocket.dispersion'),
                             'The Monte Carlo runner has not been implemented')
        from rocket import dispersion
        return dispersion

    def test_defaults_are_independent_and_configuration_is_validated(self):
        d = self.api()
        config = d.default_config()
        self.assertEqual(config['trials'], 2000)
        self.assertEqual(config['thrust_error_pct'], 3)
        config['risk_zones'].append({'name': 'water', 'east_m': 30, 'north_m': 0, 'radius_m': 10})
        self.assertEqual(d.default_config()['risk_zones'], [])
        self.assertEqual(d.validate_config({'trials': 12})['trials'], 12)
        for bad in ({'trials': True}, {'trials': 1.5}, {'trials': 0}, {'workers': 17},
                    {'seed': -1}, {'wind_speed_std_m_s': float('nan')},
                    {'thrust_error_pct': 100}, {'rail_tilt_deg': 16},
                    {'latitude_deg': 30}, {'what': 1},
                    {'risk_zones': [{'name': 'bad', 'east_m': 0, 'north_m': 0, 'radius_m': 0}]}):
            with self.subTest(bad=bad), self.assertRaises(ProjectError):
                d.validate_config(bad)

    def test_sampling_replays_prefix_and_stays_in_stated_bounds(self):
        d = self.api()
        config = d.validate_config({'trials': 400, 'seed': 83})
        rows = d.sample_inputs(config)
        short = d.sample_inputs(d.validate_config({**config, 'trials': 4, 'workers': 2}))
        self.assertEqual(rows[:4], short)
        self.assertEqual(rows, d.sample_inputs(config))
        for row in rows:
            self.assertGreaterEqual(row['wind_speed_m_s'], 0)
            self.assertTrue(.97 <= row['thrust_factor'] <= 1.03)
            self.assertTrue(.98 <= row['mass_factor'] <= 1.02)
            self.assertTrue(-.5 <= row['tilt_east_deg'] <= .5)
            self.assertTrue(-.5 <= row['tilt_north_deg'] <= .5)
        json.dumps(rows, allow_nan=False)

    def test_meteorological_wind_direction_and_zero_uncertainty(self):
        d = self.api()
        config = {'trials': 1, 'wind_speed_mean_m_s': 4, 'wind_speed_std_m_s': 0,
                  'wind_direction_std_deg': 0, 'rail_error_deg': 0,
                  'thrust_error_pct': 0, 'mass_error_pct': 0, 'density_error_pct': 0}
        row = d.sample_inputs(d.validate_config(config))[0]
        self.assertAlmostEqual(row['wind_east_m_s'], 0, places=12)
        self.assertEqual(row['wind_north_m_s'], -4)
        east = d.sample_inputs(d.validate_config({**config, 'wind_direction_mean_deg': 90}))[0]
        self.assertAlmostEqual(east['wind_east_m_s'], -4)
        self.assertAlmostEqual(east['wind_north_m_s'], 0, places=12)

    def test_spawn_worker_count_does_not_change_trials(self):
        d = self.api()
        project = default_project()
        original = copy.deepcopy(project)
        config = {'trials': 5, 'seed': 47, 'workers': 1}
        first = d.run_dispersion(project, config)
        second = d.run_dispersion(project, {**config, 'workers': 2})
        self.assertEqual(first['trials'], second['trials'])
        self.assertEqual(first['completed'], 5)
        self.assertEqual(sum(r['status']=='landed' for r in first['trials']),5)
        self.assertEqual(first['summary']['counts']['invalid_model'],sum(not r['assessment']['model_valid'] for r in first['trials']))
        self.assertEqual(first['summary']['validity']['assessed'],5)
        self.assertTrue(all('rules' in r['assessment'] for r in first['trials']))
        from rocket.launch_rules import METRICS
        self.assertTrue(all(set(METRICS)<=set(r) for r in first['trials']))
        self.assertEqual(project, original)
        self.assertEqual([r['index'] for r in first['trials']], list(range(1, 6)))
        json.dumps(second, allow_nan=False)

    def test_cancellation_returns_completed_trials_and_stops_workers(self):
        d = self.api()
        cancel = threading.Event()
        updates = []
        def progress(done, total):
            updates.append((done, total))
            if done >= 2:
                cancel.set()
        result = d.run_dispersion(default_project(), {'trials': 30, 'workers': 2}, cancel, progress)
        self.assertTrue(result['cancelled'])
        self.assertTrue(2 <= result['completed'] < 30)
        self.assertEqual(result['summary']['counts']['completed'], result['completed'])
        self.assertEqual(updates[-1][0], result['completed'])
        self.assertEqual(result['requested'], 30)

    def test_cancellation_preserves_all_already_completed_futures(self):
        d = self.api()
        cancel = threading.Event()
        class ReadyPool:
            def __init__(self, **kwargs):
                pass
            def submit(self, function, index, inputs):
                future = Future()
                future.set_result(dict(index=index, inputs=inputs, valid=True, status='landed',
                    east_m=float(index), north_m=0., apogee_m=200., deployment_altitude_m=190.,
                    flight_time_s=50., max_mach=.2, error=None, warnings=[]))
                return future
            def shutdown(self, **kwargs):
                pass
        updates = []
        def progress(completed, requested):
            updates.append(completed)
            if completed:
                cancel.set()
        with patch.object(d, 'ProcessPoolExecutor', ReadyPool):
            result = d.run_dispersion(default_project(), {'trials': 20, 'workers': 2}, cancel, progress)
        self.assertEqual(result['completed'], 4)
        self.assertEqual([row['index'] for row in result['trials']], [1, 2, 3, 4])
        self.assertEqual(updates[-1], 4)
        self.assertTrue(result['cancelled'])

    def test_cancel_before_start_and_invalid_project_do_not_launch_trials(self):
        d = self.api()
        cancel = threading.Event()
        cancel.set()
        result = d.run_dispersion(default_project(), {'trials': 3}, cancel)
        self.assertTrue(result['cancelled'])
        self.assertEqual(result['completed'], 0)
        self.assertIsNone(result['summary']['center'])
        with self.assertRaises(ProjectError):
            d.run_dispersion({'schema_version': 1}, {'trials': 1})

    def test_cancel_during_motor_preparation_returns_an_incomplete_result(self):
        d = self.api()
        cancel = threading.Event()
        def stopped(*args):
            cancel.set()
            raise ProjectError('计算已取消')
        with patch('rocket.motor.build_motor', side_effect=stopped):
            result = d.run_dispersion(default_project(), {'trials': 10}, cancel=cancel)
        self.assertTrue(result['cancelled'])
        self.assertEqual(result['completed'], 0)

    def test_non_landed_trials_are_not_fabricated_as_landing_points(self):
        d = self.api()
        p = default_project()
        p['solver']['max_time_s'] = .2
        result = d.run_dispersion(p, {'trials': 2, 'workers': 1})
        self.assertEqual(result['summary']['counts']['valid_landings'], 0)
        self.assertEqual(result['summary']['counts']['non_landed'], 2)
        self.assertTrue(all(row['east_m'] is None and row['error'] is None for row in result['trials']))
        self.assertIsNone(result['summary']['ellipse'])


if __name__ == '__main__':
    unittest.main()

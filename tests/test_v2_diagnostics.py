"""Read-only checks for supplementary diagnostics. No integrations or holdout scoring."""
import unittest
from collections import defaultdict
from unittest.mock import patch

from tools import v2_sensitivity
from tools.v2_coverage_repeat import aggregate
from tools.v2_parity import compare


class SupplementaryDiagnostics(unittest.TestCase):
    @staticmethod
    def batches():
        return [dict(batch=i, seed=3*i, rows=[
            dict(hits=h, trials=500, coverage=h/500, relative_bias=0.)
            for h in (465, 475, 485, 486)]) for i in range(20)]

    def test_pooled_counts_and_inclusive_limits(self):
        rows = aggregate(self.batches())
        self.assertEqual([(r['n'], r['hits'], r['batches_inside']) for r in rows],
                         [(10000, 9300, 20), (10000, 9500, 20),
                          (10000, 9700, 20), (10000, 9720, 0)])

    def test_missing_batches_and_overlapping_streams(self):
        batches = self.batches()
        with self.assertRaisesRegex(ValueError, 'Incomplete batch'):
            aggregate(batches[:-1])
        for offset in (0, 1):
            batches[1]['seed'] = batches[0]['seed'] + offset
            with self.assertRaisesRegex(ValueError, 'Repeated stream'):
                aggregate(batches)

    def test_development_only_and_all_modes(self):
        with patch.object(v2_sensitivity, 'load', wraps=v2_sensitivity.load) as loader:
            jobs = v2_sensitivity.selection()
        loader.assert_called_once_with('development')
        self.assertEqual(len(jobs), 72)
        modes = defaultdict(set)
        for identifier, project, mode, model in jobs:
            self.assertTrue(identifier.startswith(('development_', 'extension_')))
            self.assertTrue(project['wind']['gust_enabled'])
            modes[identifier].add((mode, model))
        self.assertEqual(len(modes), 24)
        for group in modes.values():
            self.assertEqual(group, {('A', 'standard'), ('B', 'standard'), ('B', 'openrocket23')})

    def test_parity_distinguishes_tolerance_from_exact_equality(self):
        reference = [dict(index=str(i), status='landed', order='start/end',
                          east_m='0', apogee_m='1000') for i in range(1000)]
        trial = [row.copy() for row in reference]
        trial[0].update(east_m='0.000001', apogee_m='1000.000009')
        report = compare(reference, trial)
        self.assertEqual(report['exact_rows'], 999)
        self.assertFalse(report['exact'])
        self.assertTrue(report['within_tolerance'])
        trial[1]['status'] = 'truncated'
        trial[2]['order'] = 'end/start'
        trial[3]['east_m'] = '0.0000011'
        trial[4]['apogee_m'] = '1000.000011'
        report = compare(reference, trial)
        self.assertFalse(report['within_tolerance'])
        self.assertEqual(report['violations'], [[1, 'status'], [2, 'order'],
                                                 [3, 'east_m'], [4, 'apogee_m']])

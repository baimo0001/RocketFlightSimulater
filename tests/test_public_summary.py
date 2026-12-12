import csv
import json
import unittest

from tools.public_summary_validation import SOURCE, UPSTREAM, replay
from tools.rules_dataset import verify_fingerprint


class PublicSummaryTests(unittest.TestCase):
    def test_registry_distinguishes_source_inventory_from_completed_replays(self):
        with (SOURCE.parent/'rocketpy_examples.csv').open(encoding='utf-8', newline='') as stream:
            entries = list(csv.DictReader(stream))
        self.assertEqual(len(entries), 17)
        self.assertEqual(len({r['git_blob_sha1'] for r in entries}), 17)
        self.assertEqual(sum(r['notebook_model']=='SolidMotor' for r in entries), 12)
        self.assertTrue(all(r['notebook_at_fixed_revision'].startswith(UPSTREAM) for r in entries))
        completed = {r['example']:r['project_replay'] for r in entries if r['project_replay']!='not_replayed'}
        self.assertEqual(completed, {'Bella Lui':'time_series', 'Notre Dame 2020':'time_series',
                                     'Valetudo':'summary_only'})

    def test_replay_preserves_the_valetudo_misses(self):
        saved = json.loads((SOURCE/'summary.json').read_text(encoding='utf-8'))
        verify_fingerprint(saved)
        replayed = replay()
        self.assertEqual(saved['rules_sha256'], replayed['rules_sha256'])
        self.assertEqual(saved['reference'], replayed['reference'])
        self.assertEqual(saved['source_sha256'], replayed['source_sha256'])
        self.assertEqual([r['model'] for r in replayed['rows']], ['legacy', 'crossflow'])
        for actual, expected in zip(replayed['rows'], saved['rows']):
            for output in ('apogee_m', 'distance_m'):
                self.assertAlmostEqual(actual[output], expected[output], delta=.05)
            self.assertTrue(actual['landing_label'])
            self.assertTrue(actual['apogee_label'])
            self.assertIn('error_rules_extrapolation', actual['scope_flags'])
            self.assertEqual(actual['error_flags'], expected['error_flags'])
        self.assertEqual(replayed['rows'][0]['error_flags'], [])
        self.assertIn('error_rules_no_positives_apogee_label', replayed['rows'][1]['scope_flags'])
        self.assertEqual(replayed['rows'][1]['error_flags'], ['error_landing_label'])

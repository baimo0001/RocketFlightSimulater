"""Lock the original evidence; a non-passing audit must still be reproducible."""
import tempfile
import unittest
from pathlib import Path

from tools.v2_audit import ARCHIVE, audit, breakdown, read_locked, warning_checks


class Evidence(unittest.TestCase):
    def test_read_only_audit(self):
        report, failed = audit()
        self.assertEqual(report['duration_pairs'],
                         dict(both=2, geometry_only=31, matched_only=2, neither=25))
        self.assertEqual((len(failed), report['non_tumble_violations']), (37, 32))
        self.assertEqual(failed[0]['id'], 'prospective_35_matched')
        self.assertIn('duration', report['failed'])
        self.assertIn('landing_10_recall', report['unassessed'])
        self.assertTrue(report['checks']['landing_10_false_positive_rate'])
        self.assertEqual((report['ascents'], report['confirmed_in_ascents']), (12, 1))

    def test_duplicate_or_missing_partner_is_an_error(self):
        _, _, rows = read_locked()
        with self.assertRaises(ValueError):
            breakdown(rows[:-1], .05)
        with self.assertRaises(ValueError):
            breakdown(rows + rows[:1], .05)
        edge = rows[:2]
        for r in edge:
            r.update(t_dep=0., ref_duration_s=0., t_land=.05)
        self.assertEqual(breakdown(edge, .05)[0], {'both': 1})

    def test_unknown_is_distinct_from_zero(self):
        self.assertIsNone(warning_checks(dict(assessment=None))['recall'])
        self.assertEqual(warning_checks(dict(assessment=dict(recall=.95, false_positive_rate=.10))),
                         dict(recall=True, false_positive_rate=False))

    def test_changed_row_is_detected(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for name in ('prospective.json', 'rules_v4.json', 'protocol.json'):
                (folder/name).write_bytes((ARCHIVE/name).read_bytes())
            raw = (ARCHIVE/'prospective.csv').read_bytes()
            (folder/'prospective.csv').write_bytes(raw.replace(b'prospective_01_', b'other_', 1))
            with self.assertRaisesRegex(ValueError, 'Observation fingerprint'):
                read_locked(folder)


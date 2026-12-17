import unittest
import numpy as np


class ReviewDesign(unittest.TestCase):
    def test_discrete_crossing_and_group_identity(self):
        from tools.validation_design import design,vector_labels
        rows=design('development')
        self.assertGreaterEqual(len(rows),300)
        groups={r['configuration'] for r in rows}
        self.assertGreaterEqual(len(groups),60)
        for g in groups:
            sub=[r for r in rows if r['configuration']==g]
            self.assertEqual(len({r['geometry'] for r in sub}),1)
            self.assertEqual(len({(r['project']['launch']['rail_length_m'],r['drag_mode']) for r in sub}),6)
        self.assertEqual(len({r['geometry'] for r in rows}),len(groups))
        self.assertEqual(len({r['seed'] for r in rows}),len(rows))
        self.assertTrue(any(r['project']['wind']['gust_enabled'] for r in rows))
        self.assertGreater(np.ptp([r['project']['launch']['rail_azimuth_deg'] for r in rows]),300.)
        r=vector_labels(100.,100.,0.,dict(apogee_m=100.,east_m=0.,north_m=100.),0.)
        self.assertTrue(r['landing_10'])
        self.assertFalse(r['apogee_5'])
        self.assertAlmostEqual(r['along_error_m'],100.)
        self.assertAlmostEqual(abs(r['cross_error_m']),100.)
        r=vector_labels(100.,3.,0.,dict(apogee_m=100.,east_m=0.,north_m=0.),90.)
        self.assertFalse(r['landing_5'])

    def test_seed_recreates_design(self):
        from tools.validation_design import design,recreate
        for split in ('development','holdout'):
            from tools.rules_dataset import digest
            self.assertEqual(digest(recreate(split)),digest(design(split)))

    def test_zero_duration_spike_cannot_trigger_scope(self):
        from rocket.launch_rules import default_profile,evaluate_rules
        s=dict(max_alpha_deg=20.,alpha_over_10_duration_s=0.)
        rows=evaluate_rules(s,default_profile())
        self.assertEqual(next(r for r in rows if r['id']=='small_angle_scope')['severity'],'pass')

    def test_warning_outside_and_missing(self):
        from rocket.risk import evaluate,features
        self.assertEqual(evaluate({},None)['state'],'unassessed')
        self.assertIsNone(features({},{}).get('free_minimum_static_margin_cal'))
        rules=dict(bounds={'rail_exit_alpha_deg':[1.,10.]},models={})
        self.assertEqual(evaluate({'rail_exit_alpha_deg':12.},rules)['state'],'unassessed')

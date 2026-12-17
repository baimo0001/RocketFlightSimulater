import unittest
import numpy as np


class FlightCards(unittest.TestCase):
    def test_missing_landing_or_weather_never_counts_as_pass(self):
        from tools.flight_cards import pit
        points=np.random.default_rng(8).normal(size=(64,2))
        self.assertIsNone(pit(None,points,True))
        self.assertIsNone(pit([0.,0.],points,False))
        origin=pit([0.,0.],points,True)
        outside=pit([40.,80.],points,True)
        self.assertTrue(origin['covered'])
        self.assertFalse(outside['covered'])
        self.assertEqual(outside['east_pit'],1.)
        self.assertGreater(outside['radial_pit'],origin['radial_pit'])

    def test_pit_aggregate_has_no_artificial_coverage(self):
        from tools.flight_cards import pit_summary,pit
        self.assertIsNone(pit_summary([dict(pit=None)])['coverage'])
        pts=np.random.default_rng(77).normal(size=(50,2))
        summary=pit_summary([dict(pit=pit([0,0],pts,True)),dict(pit=None)])
        self.assertEqual(sum(summary['radial_pit']),1)
        self.assertEqual(summary['coverage'],1.)

    def test_valkyrie_reanalysis_is_not_measured_wind(self):
        import json
        from tools.flight_cards import OUTPUT
        cards=json.loads((OUTPUT/'flight_cards.json').read_text())['cards']
        v=next(r for r in cards if r['name']=='Valkyrie')
        self.assertEqual(v['kind'],'ascent')
        self.assertFalse(v['measured_wind'])
        self.assertIsNone(v['pit'])
        self.assertEqual(v['risk'],'unassessed')
        self.assertIsNotNone(v['predicted_m'])
        self.assertAlmostEqual(v['observed_m'],2059.0244,places=3)
        self.assertEqual(v['summary_apogee_m'],2098.02)
        self.assertTrue(v['weather_utc'].startswith('2025-07-26'))
        self.assertEqual(len(v['surface_sensitivity']),4)

    def test_immutable_record_index(self):
        from tools.flight_cards import OUTPUT
        from tools.rules_dataset import verify_fingerprint
        import json
        data=json.loads((OUTPUT/'flight_cards.json').read_text())
        verify_fingerprint(data)
        self.assertEqual(len(data['cards']),17)
        for card in data['cards']:
            for key in ('source','license','notebook_sha1','weather','recovery','altimeter','uncertainty','limitation'):
                self.assertIn(key,card)
            if not card['measured_wind']:self.assertIsNone(card['pit'])
        self.assertEqual(len({r['name'] for r in data['cards']}),17)

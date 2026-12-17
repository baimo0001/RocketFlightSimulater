"""Independent checks on published tables. Do not fit or score a holdout."""
import csv
import json
from pathlib import Path
import unittest

import numpy as np


ROOT=Path(__file__).resolve().parents[1]
REVIEW=ROOT/'validation/review'


def rows(file):
    with (REVIEW/file).open(encoding='utf8') as f:
        return list(csv.DictReader(f))


class ArchivedEvidence(unittest.TestCase):
    def test_technical_report_is_consistent_with_tables(self):
        from tools.acceptance_review import checks,metrics
        from tools.paired_review import assess
        from tools.rules_dataset import verify_fingerprint
        frozen=metrics()
        verify_fingerprint(frozen)
        self.assertEqual((frozen['total'],frozen['assessed']),(60,58))
        for label,counts in [('apogee_5',(15,2,0,41)),('landing_10',(30,4,0,24))]:
            notice=frozen['assessed_only'][label]['warning']
            self.assertEqual(tuple(notice[key] for key in ('tp','fp','fn','tn')),counts)
        result=checks()
        self.assertFalse(result['coverage_loo'])
        self.assertFalse(result['landing_10_prospective_primary'])
        self.assertFalse(result['landing_pit'])
        self.assertTrue(result['apogee_5_prospective_primary'])
        comparisons=rows('paired.csv')
        self.assertEqual(len(comparisons),1080)
        alt=rows('coefficient.csv')
        self.assertEqual(len(alt),240)
        for row in comparisons+alt:
            for k in ('apogee','radial','vector'):row[k]=float(row[k])
            self.assertLessEqual(float(row['step_fraction']),.05)
            self.assertEqual(row['status'],'landed')
        for values,name in ((comparisons,'paired_metrics'),
                            ([r for r in comparisons if r['variant'] in ('base','both')]+alt,'coefficient_metrics')):
            observed=assess(values)
            expected=json.loads((REVIEW/(name+'.json')).read_text())
            self.assertEqual(set(expected),set(observed))
            for group,v in observed.items():
                for output,effects in v.items():
                    for variant,stats in effects.items():
                        for metric,value in stats.items():
                            self.assertAlmostEqual(value,expected[group][output][variant][metric],places=9)

    def test_tight_and_degraded_pair_identity(self):
        baseline={(row['id'],row['mode'],row['variant']):row for row in rows('paired.csv')}
        tight=rows('tight.csv')
        self.assertEqual(len(tight),40)
        for r in tight:
            ref=baseline[r['id'],r['mode'],r['variant']]
            self.assertLessEqual(float(r['step_fraction']),.05)
            for k in ('height','east','north'):
                error=abs(float(r[k])-float(ref[k]))/max(1.,abs(float(r[k])))
                self.assertLess(error,1.11e-8)
        ids={identifier for (identifier,mode,variant),r in baseline.items() if mode=='B' and variant=='both'
             and any(float(r[k])-float(baseline[identifier,mode,'base'][k])>1. for k in ('apogee','vector'))}
        traces=rows('trace_differences.csv')
        self.assertEqual(len(ids),38)
        self.assertEqual(ids,{row['id'] for row in traces})
        for row in traces:self.assertLess(abs(float(row['rail_delta_m'])),1e-9)
        for key,expected in [('alpha_deg',.43165),('normal_n',.49165),('moment_nm',.42165),('lateral_m',.78165)]:
            values=[float(r[key+'_first_s']) for r in traces if r[key+'_first_s']]
            self.assertAlmostEqual(float(np.median(values)),expected,places=5)

    def test_weather_utc_and_cards(self):
        from tools.historical_weather import snapshot,wind_components
        from tools.fetch_flight_records import manifest
        self.assertEqual(len(manifest()),78)
        np.testing.assert_allclose(wind_components(3.,90.),[-3.,0.],atol=1.e-12)
        w,meta=snapshot('prometheus','2022-06-24T15:17:16',1401.)
        self.assertTrue(np.all(np.diff(w.table[:,1])<0))
        self.assertEqual(meta['wind_type'],'archived_forecast')
        with self.assertRaises(ValueError):snapshot('prometheus','2023-06-24T15:17:16',1401.)
        cards=json.loads((REVIEW/'flight_cards.json').read_text())['cards']
        self.assertEqual(sum(c['kind']=='ascent' for c in cards),12)
        self.assertEqual(sum(c['kind']=='summary' for c in cards),1)
        self.assertEqual(sum(c['confirmed_landing'] for c in cards),2)
        for card in cards:
            if card['predicted_m'] is not None:
                self.assertTrue(card['outside'])
                self.assertEqual(card['risk'],'unassessed')
        sensitivity=rows('valetudo_sensitivity.csv')
        self.assertEqual(len(sensitivity),6)
        selected=next(r for r in sensitivity if float(r['speed_m_s'])==0. and float(r['delay_s'])==1.)
        self.assertAlmostEqual(float(selected['signed_error_pct']),-48.539,places=3)

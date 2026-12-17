"""Retrospective checks are read-only. Never run another independent trial in CI."""
import csv
import hashlib
import unittest

from tools.rules_dataset import ROOT,verify_fingerprint
from tools.v2_audit import ARCHIVE,read,read_locked
from tools.v2_recovery_replay import describe
from tools.v2_revised_checks import pooled,intersects,revised
from tools.v2_parity import read as table
from tools.v2_flight_pair import stats

DATA=ROOT/'validation/v2_diagnostics'


class RetrospectiveChecks(unittest.TestCase):
    def test_independent_sample_is_complete_and_original_decision_kept(self):
        plan,result,rows=read_locked()
        snapshot=read(DATA,'deployment_states')
        verify_fingerprint(snapshot)
        self.assertEqual(snapshot['protocol'], plan['sha256'])
        self.assertEqual(snapshot['observations'], result['rows_sha256'])
        matched=read(DATA,'matched')
        self.assertEqual(matched['snapshot'],snapshot['sha256'])
        self.assertIsNone(matched['full_gate'])
        values=table(DATA/'matched.csv')
        self.assertEqual(hashlib.sha256((DATA/'matched.csv').read_bytes()).hexdigest(),matched['table_sha256'])
        self.assertEqual(len(values),120)
        self.assertEqual([r['id'] for r in rows],[r['id'] for r in values])
        self.assertEqual(set(snapshot['states']),{r['id'] for r in values})
        for old,new in zip(rows,values):
            for field in ('full_delta_s','matched_delta_s','log_delay_s'):
                new[field]=float(new[field])
            self.assertEqual(abs(new['full_delta_s']),old['descent_abs_s'])
        self.assertEqual(describe(values),matched['all'])
        self.assertEqual(matched['all']['full']['outside'],37)
        self.assertEqual(matched['passed'],matched['all']['matched']['p95']<=.05)

    def test_paired_ascent_enforces_card_identity(self):
        cards={c['name']:c for c in read(ARCHIVE,'flight_cards')['cards'] if c['kind']=='ascent'}
        rows=table(DATA/'paired_flights.csv')
        self.assertEqual(len(rows),12)
        self.assertEqual(set(cards),{r['name'] for r in rows})
        for row in rows:
            observed=cards[row['name']]['observed_m']
            self.assertEqual(observed,float(row['observed_m']))
            self.assertAlmostEqual(cards[row['name']]['predicted_m'],float(row['standard2_m']),delta=1.e-6)
            for profile,key in (('tag16_m','signed16_pct'),('standard2_m','signed2_pct')):
                row[key]=float(row[key])
                self.assertAlmostEqual(row[key],100.*(float(row[profile])/observed-1.))
        report=read(DATA,'paired_flights')
        for key,value in stats(rows).items():
            self.assertEqual(value,report[key])

    def test_interval_intersection_uses_both_endpoints(self):
        self.assertTrue(intersects([.93,.94]) and intersects([.96,.99]))
        self.assertFalse(intersects([.93,.9399]) or intersects([.961,.98]))
        report=pooled(read(DATA,'parabolic_repeat'))
        expected=read(DATA,'coverage')
        for r, stored in zip(report['rows'],expected['rows'],strict=True):
            self.assertEqual(r,stored)
            self.assertEqual((r['additional']['n'],r['all_21']['n']),(10000,10500))
        self.assertFalse(report['rows'][1]['original_pass'])
        self.assertLess(report['rows'][-1]['additional']['estimate'],.94)

    def test_detailed_repeats_include_trajectory_identity(self):
        from tools.v2_revised_checks import report
        folder = DATA/'parity'
        expected = read(DATA,'same_binary')
        actual = report(folder/'first.csv',folder/'second.csv',ARCHIVE/'arm64_1000.csv')
        self.assertEqual(actual,expected)
        self.assertTrue(actual['same_build_exact'])
        self.assertEqual(actual['same_build_rows'],1000)
        self.assertTrue(all(r['result_sha256'].isalnum() for r in table(folder/'first.csv')))

    def test_desktop_preview_and_export_have_separate_timings(self):
        import numpy as np
        for key in ('curves','curves_polling'):
            r=read(DATA,key)
            rows=r['warm']
            self.assertEqual(len(rows),20)
            self.assertTrue(r['post_hoc'])
            self.assertEqual(r['missing_preview'],sum('preview' not in row for row in rows))
            for stage in ('preview','primary','chart','including_comparison'):
                self.assertAlmostEqual(r['p95'][stage],np.percentile([a[stage] for a in rows],95))
            for row in [r['cold']]+rows:
                self.assertLess(row['preview'],row['chart'])
                self.assertLessEqual(row['primary'],row['chart'])
                self.assertLessEqual(row['chart'],row['including_comparison'])

    def test_vector_tolerance_and_discrete_fields(self):
        base=table(ARCHIVE/'arm64_1000.csv')
        i=next(i for i,a in enumerate(base) if a['status']=='landed')
        base[i].update(east_m='0',north_m='0',time_s='0')
        trial=[dict(r) for r in base]
        trial[i].update(east_m='.001',time_s='.001')
        self.assertTrue(revised(base,trial)['revised_pass'])
        trial[i].update(east_m='.0008',north_m='.0008')
        self.assertFalse(revised(base,trial)['revised_pass'])
        for field in ('order','status','project_hash'):
            trial[i]=dict(base[i])
            trial[i][field]='bad'
            self.assertFalse(revised(base,trial)['revised_pass'])
        trial[i]=dict(base[i],time_s='.00101')
        self.assertFalse(revised(base,trial)['revised_pass'])

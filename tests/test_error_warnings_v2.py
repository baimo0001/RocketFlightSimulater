import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from tools.rules_dataset import labels, FEATURES, digest, verify_fingerprint
from tools.error_warning_fit import fit_output, confusion, select_threshold, roc
from rocket.error_warnings import load_rules, load_deployment_gate, evaluate_error_warnings
from rocket.project import default_project


class ErrorWarningsV2Tests(unittest.TestCase):
    def test_strict_output_labels_and_zero_range_are_finite(self):
        ref=dict(apogee_m=100.,distance_m=0.)
        self.assertFalse(labels(105.,5.,ref)['apogee_label'])
        self.assertFalse(labels(105.,5.,ref)['landing_label'])
        r=labels(105.01,5.01,ref)
        self.assertTrue(r['apogee_label']);self.assertTrue(r['landing_label'])
        self.assertIsNone(r['landing_relative_error']);json.dumps(r,allow_nan=False)
        self.assertFalse(labels(100.,110.,dict(apogee_m=100.,distance_m=100.))['landing_label'])
        self.assertTrue(labels(100.,110.01,dict(apogee_m=100.,distance_m=100.))['landing_label'])
        with self.assertRaises(ValueError):labels(100.,0.,dict(apogee_m=0.,distance_m=0.))

    def test_no_positives_is_undefined_not_perfect_recall(self):
        c=confusion([False,False],[False,False])
        self.assertIsNone(c['recall']);self.assertIsNone(c['precision'])
        self.assertIsNone(select_threshold([False,False],[.1,.2],'notice'))
        self.assertIsNone(roc([False,False],[.1,.2])['auc'])

    def test_test_configuration_labels_cannot_select_its_threshold(self):
        rows=[dict(id=f'{g}_{i}',configuration=str(g),apogee_label=(g+i)%3==0,
                   **{k:float(g+i*.1) for k in FEATURES}) for g in range(5) for i in range(4)]
        _,before=fit_output(rows,'apogee_label')
        changed=copy.deepcopy(rows)
        for row in changed:
            if row['configuration']=='2':row['apogee_label']=not row['apogee_label']
        _,after=fit_output(changed,'apogee_label')
        fold=lambda report:next(r for r in report['folds'] if r['held_out']=='2')
        self.assertEqual(fold(before),fold(after))
        self.assertNotIn('2',fold(before)['training_configurations'])
        values=lambda report:[r['score'] for r in report['outer_predictions'] if r['configuration']=='2']
        self.assertEqual(values(before),values(after))

    def test_frozen_dataset_rules_and_prospective_design_are_linked(self):
        root=Path(__file__).parents[1]/'validation/rules_v2'
        rules=load_rules();manifest=json.loads((root/'prospective_design.json').read_text())
        self.assertEqual(rules['sha256'],manifest['rules_sha256'])
        self.assertEqual(rules,json.loads((root/'rules_v2.json').read_text()))
        self.assertEqual(rules['sha256'],digest({k:v for k,v in rules.items() if k!='sha256'}))
        self.assertEqual(len({r['configuration'] for r in manifest['rows']}),30)
        self.assertEqual(load_deployment_gate()['rules_sha256'],rules['sha256'])
        verify_fingerprint(manifest)
        manifest['rows'][0]['wind_m_s']+=.1
        with self.assertRaises(ValueError):verify_fingerprint(manifest)

    def test_only_precision_eligible_error_rules_can_exclude(self):
        p=default_project();p['attitude']['mode']='B';rules=copy.deepcopy(load_rules())
        for model in rules['models'].values():
            for output in model['outputs'].values():
                output.update(tree=dict(score=.99),positives=2,thresholds=dict(notice=.2,exceeded=.9),exclusion_enabled=False)
        gate=copy.deepcopy(load_deployment_gate())
        with patch('rocket.error_warnings.load_rules',return_value=rules),patch('rocket.error_warnings.load_deployment_gate',return_value=gate):
            rows=evaluate_error_warnings({},p,'landed','B')
            self.assertEqual([r['severity'] for r in rows if r['category']=='error_warning'],['warning','warning'])
            rules['models']['legacy']['outputs']['landing_label']['exclusion_enabled']=True
            rows=evaluate_error_warnings({},p,'landed','B')
            self.assertFalse(any(r['severity']=='fail' for r in rows))
            gate['models']['legacy']['landing_label']['enabled']=True
            rows=evaluate_error_warnings({},p,'landed','B')
            self.assertEqual([r['id'] for r in rows if r['severity']=='fail'],['error_landing_label'])
        self.assertFalse(any(o['exclusion_enabled'] for m in load_rules()['models'].values() for o in m['outputs'].values()))


if __name__=='__main__':unittest.main()

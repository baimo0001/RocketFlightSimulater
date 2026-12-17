import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from tools.rules_dataset import labels, FEATURES, digest, verify_cases, verify_fingerprint, DATA
from tools.evaluate_rules_v2 import verify_holdout, verify_design
from tools.error_warning_fit import fit_output, confusion, select_threshold, roc
from rocket.error_warnings import load_rules, load_deployment_gate, evaluate_error_warnings
from rocket.project import default_project


class ErrorWarningsV2Tests(unittest.TestCase):
    def test_published_case_tables_match_grouped_and_frozen_predictions(self):
        from tools.rules_case_tables import case_table
        for name in ('training','prospective'):
            self.assertEqual((DATA/f'{name}_cases.csv').read_text(encoding='utf-8'),
                             case_table(name=='prospective'))

    def test_missing_duplicate_and_mislabeled_cases_rejected_even_if_rehashed(self):
        inputs=json.loads((DATA/'training_inputs.json').read_text())
        data=json.loads((DATA/'paired.json').read_text())
        verify_cases(data,inputs,90)
        for change in ('drop','duplicate','flip'):
            with self.subTest(change=change):
                bad=copy.deepcopy(data)
                indices=[i for i,r in enumerate(bad['rows']) if r['attitude']=='B']
                first=bad['rows'][indices[0]]
                if change=='drop':bad['rows'].pop(indices[0])
                if change=='duplicate':bad['rows'][indices[1]]=first
                if change=='flip':first['landing_label']=not first['landing_label']
                bad.pop('sha256')
                bad['sha256']=digest(bad)
                with self.assertRaises(ValueError):verify_cases(bad,inputs,90)

    def test_renaming_a_training_geometry_does_not_make_it_independent(self):
        training=json.loads((DATA/'training_inputs.json').read_text())
        design=json.loads((DATA/'prospective_design.json').read_text())
        design['rows'][0]['project']['body']=training['rows'][0]['project']['body']
        with self.assertRaisesRegex(ValueError,'geometry'):
            verify_design(design,training)

    def test_runtime_matches_every_frozen_prospective_decision_and_precision_gate(self):
        rules=load_rules()
        gate=load_deployment_gate()
        inputs=json.loads((DATA/'prospective_inputs.json').read_text())
        data=json.loads((DATA/'prospective.json').read_text())
        report=json.loads((DATA/'prospective_evaluation.json').read_text())
        verify_holdout(rules,data,inputs)
        verify_fingerprint(report)
        self.assertEqual(report['rules_sha256'],rules['sha256'])
        self.assertEqual(report['dataset_sha256'],data['sha256'])
        self.assertEqual(gate['prospective_sha256'],report['sha256'])
        projects={e['id']:e['project'] for e in inputs['rows']}
        for name,model in rules['models'].items():
            for label,tree in model['outputs'].items():
                metrics=report['models'][name]['outputs'][label]['metrics']
                precision=metrics['exceeded']['precision']
                decision=gate['models'][name][label]
                self.assertEqual(decision['prospective_precision'],precision)
                self.assertEqual(decision['enabled'],tree['exclusion_enabled'] and (precision or 0)>=.9)
                archived={p['id']:p for p in metrics['notice']['predictions']}
                self.assertEqual(set(archived),set(projects))
                for row in data['rows']:
                    if row['model']!=name:continue
                    expected=archived[row['id']]
                    self.assertEqual(row[label],expected['label'])
                    project=copy.deepcopy(projects[row['id']])
                    project['body']['crossflow_enabled']=name=='crossflow'
                    checks={r['id']:r for r in evaluate_error_warnings(row,project,'landed','B')}
                    if not tree['positives']:
                        self.assertEqual(checks['error_rules_no_positives_'+label]['category'],'scope')
                        self.assertNotIn('error_'+label,checks)
                        self.assertFalse(expected['prediction'])
                        continue
                    result=checks['error_'+label]
                    self.assertEqual(result['category'],'error_warning')
                    self.assertEqual(result['value'],expected['score'])
                    self.assertEqual(result['severity']!='pass',expected['prediction'])
                    self.assertNotEqual(result['severity'],'fail')

    def test_trial_wind_reaches_warning_features_without_changing_project(self):
        from rocket.kernel import integrate_flight
        from rocket.motor import build_motor
        from rocket.error_warnings import score
        project=default_project()
        project['attitude']['mode']='B'
        project['wind']['speed_m_s']=0.
        env={'wind_east_m_s':3.,'wind_north_m_s':-4.,'archived_v2':True}
        with patch('rocket.error_warnings.score',wraps=score) as scoring:
            flight=integrate_flight(project,build_motor(project),environment=env,retain_samples=False)
        self.assertEqual(flight['status'],'landed')
        self.assertEqual([call.args[1]['wind_m_s'] for call in scoring.call_args_list],[5.,5.])
        self.assertEqual(project['wind']['speed_m_s'],0.)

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

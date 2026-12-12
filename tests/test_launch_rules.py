import copy
import json
import math
from pathlib import Path
import tempfile
import unittest
from rocket.launch_rules import (METRICS, default_profile, evaluate_rules, validate_profile,
                                 calibration_envelope, calibration_extrapolation, legacy_profile, migrate_profile)
from rocket.project import ProjectError, default_project, save_project, load_project, validate_project


class LaunchRulesTests(unittest.TestCase):
    def test_comparator_boundaries_and_warning_failure_order(self):
        for comparison, expected in [('<','pass'), ('<=','warning'), ('>','pass'), ('>=','warning')]:
            profile=legacy_profile(); row=profile['rules'][0]
            row.update(operator=comparison,warning=10.,failure=5. if comparison[0]=='<' else 15.)
            profile['rules']=[row];validate_profile(profile)
            self.assertEqual(evaluate_rules({row['metric']:10.,'rail_exit_speed_m_s':20.},profile)[0]['severity'],expected)
            value=4. if comparison[0]=='<' else 16.
            self.assertEqual(evaluate_rules({row['metric']:value,'rail_exit_speed_m_s':20.},profile)[0]['severity'],'fail')
            row['warning'],row['failure']=row['failure'],row['warning']
            with self.assertRaises(ProjectError):validate_profile(profile)

    def test_profile_validation_persistence_and_legacy_migration(self):
        p=default_project();p['site_rules']['name']='试验场甲';p['site_rules']['rules'][1]['threshold']=18.
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'p.json';save_project(p,target)
            self.assertEqual(load_project(target)['site_rules'],p['site_rules'])
            del p['site_rules'];target.write_text(json.dumps(p))
            self.assertEqual(load_project(target)['site_rules'],default_profile())
        for key,value in [('metric','unknown'),('operator','!='),('threshold',float('nan')),('enabled',1),('id',''),('category','error_warning'),('severity','unknown')]:
            profile=default_profile();profile['rules'][0][key]=value
            with self.subTest(key=key),self.assertRaises(ProjectError):validate_profile(profile)
        profile=default_profile();profile['rules'].append(copy.deepcopy(profile['rules'][0]))
        with self.assertRaises(ProjectError):validate_profile(profile)

    def test_scope_and_safety_v2_boundary_and_old_limits_migrate(self):
        profile=default_profile()
        for rule in profile['rules']:
            single={**profile,'rules':[rule]}
            for delta in (-1e-5,0.,1e-5):
                value=rule['threshold']+delta
                result=evaluate_rules({rule['metric']:value,'rail_exit_speed_m_s':value if rule['metric']=='rail_exit_speed_m_s' else 20.},single)[0]
                from rocket.launch_rules import OPERATORS
                self.assertEqual(result['severity'],rule['severity'] if OPERATORS[rule['operator']](value,rule['threshold']) else 'pass')
        legacy=legacy_profile();legacy['rules'][1]['warning']=18.
        migrated=migrate_profile(legacy)
        self.assertEqual(next(r['threshold'] for r in migrated['rules'] if r['id']=='rail_speed_warning'),18.)
        self.assertFalse(any(r['id'].startswith('empirical_') for r in migrated['rules']))
        self.assertTrue(all(r['severity']=='warning' for r in migrated['rules'] if r['category']=='scope'))
        legacy['notice']='自定义场地说明'
        legacy['rules'][0]['id']='empirical_custom_safety'
        migrated=migrate_profile(legacy)
        self.assertTrue(migrated['notice'].startswith('自定义场地说明'))
        self.assertTrue(any(r['id']=='empirical_custom_safety_warning' for r in migrated['rules']))
        legacy=legacy_profile();legacy['rules']=[legacy['rules'][-1]]
        self.assertEqual(validate_profile(migrate_profile(legacy))['rules'],[])

    def test_missing_events_and_calibration_extrapolation_are_visible(self):
        rows=evaluate_rules({},default_profile(),status='no_liftoff')
        self.assertEqual({r['id'] for r in rows if r['severity']=='fail'},{'no_rail_exit','incomplete_flight'})
        self.assertTrue(any(r['severity']=='unavailable' for r in rows))
        summary=dict(max_mach=.3,max_dynamic_pressure_pa=4000.,max_alpha_deg=12.,apogee_m=240.)
        saved={'flight_envelope':calibration_envelope(summary)}
        self.assertEqual(calibration_extrapolation(summary,saved),[])
        changed={**summary,'max_mach':.4}
        self.assertEqual(calibration_extrapolation(changed,saved)[0]['id'],'calibration_extrapolation_max_mach')
        self.assertEqual(calibration_extrapolation(summary,{'fitted_k':1.2})[0]['severity'],'warning')
        p=default_project();p['flight_calibration']={'flight_envelope':{'max_mach':-1.}}
        with self.assertRaises(ProjectError):validate_project(p)

    def test_diagnostics_match_event_vectors_and_mass(self):
        from tools.validate_3d import wind_project
        from rocket.kernel import integrate_flight
        from rocket.mass import MassModel
        from rocket.motor import build_motor
        p=wind_project(2.,5.);p['attitude']['mode']='B';motor=build_motor(p)
        flight=integrate_flight(p,motor);s=flight['summary']
        self.assertTrue(set(METRICS)<=set(s))
        event=next(e for e in flight['events'] if e['event']=='deployment')
        sample=next(r for r in flight['samples'] if r['time_s']==event['time_s'])
        self.assertAlmostEqual(s['deployment_speed_m_s'],sample['speed_m_s'])
        self.assertAlmostEqual(s['deployment_flight_path_angle_deg'],math.degrees(math.atan2(sample['velocity_m_s'],math.hypot(sample['velocity_east_m_s'],sample['velocity_north_m_s']))))
        self.assertAlmostEqual(s['landing_energy_j'],.5*MassModel(p,motor).at(s['flight_time_s']).mass_kg*s['landing_speed_m_s']**2)
        self.assertGreater(s['rail_exit_static_margin_cal'],2.)
        self.assertGreater(s['max_dynamic_pressure_pa'],100.)
        self.assertGreater(s['launch_thrust_weight_ratio'],5.)
        self.assertGreaterEqual(s['max_alpha_all_deg'],s['max_alpha_deg'])
        p['solver']['output_step_s']=100.
        self.assertEqual(integrate_flight(p,motor,retain_samples=False)['summary'],s)

    def test_recorded_90_case_confusion_matrix_is_not_claimed_as_acceptance(self):
        from tools.derive_validity_envelope import fit_envelope
        path=Path(__file__).parents[1]/'docs/validation/validity-envelope.json'
        saved=json.loads(path.read_text());report,_=fit_envelope(saved['rows'])
        self.assertEqual(report['sample_count'],90)
        self.assertEqual((report['true_positive'],report['false_negative'],report['false_positive'],report['true_negative']),(40,0,21,29))
        self.assertEqual(report['recall'],1.)
        self.assertEqual(report['mandatory_mach_false_positive_floor'],.18)
        self.assertFalse(report['acceptance']['false_positive_below_10_percent'])

    def test_zero_speed_apogee_opening_has_no_defined_flight_path_angle(self):
        from rocket.kernel import integrate_flight
        from rocket.motor import build_motor
        p=default_project();p['attitude']['mode']='B';p['recovery']['delay_s']=0.
        summary=integrate_flight(p,build_motor(p),retain_samples=False)['summary']
        self.assertLess(summary['deployment_speed_m_s'],1e-9)
        self.assertIsNone(summary['deployment_flight_path_angle_deg'])

    def test_false_positive_attribution_does_not_double_count_overlapping_rules(self):
        from tools.analyze_validity_errors import analyze
        source=Path(__file__).parents[1]/'docs/validation/validity-envelope.json'
        report=analyze(json.loads(source.read_text())['rows'])
        self.assertEqual(report['confusion']['false_positive'],21)
        self.assertEqual(report['confusion']['false_positive_rate'],.42)
        self.assertAlmostEqual(report['confusion']['false_discovery_rate'],21/61)
        self.assertEqual(report['false_positive_rule_combinations'],{
            'mach':9,'empirical_wind_ratio':8,'empirical_rail_speed+empirical_wind_ratio':4})
        by_rule={r['rule']:r for r in report['rule_attribution']}
        self.assertEqual(by_rule['mach']['without_rule']['false_positive_rate'],.24)
        self.assertEqual(by_rule['empirical_wind_ratio']['without_rule']['false_negative'],13)
        self.assertEqual(by_rule['empirical_rail_speed']['without_rule']['false_negative'],8)
        self.assertEqual(report['legacy_10_degree_angle']['false_positive_rate'],1.)


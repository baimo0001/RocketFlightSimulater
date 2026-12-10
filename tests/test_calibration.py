import copy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
import numpy as np

from rocket.calibration import fit_drag_scale, validate_transfer, leave_one_out
from rocket.measurements import read_altimeter, align_altimeter
from rocket.pipeline import run_project
from rocket.project import default_project, ProjectError, save_project, load_project


def synthetic_record(project, k=1.35, seed=7, spike=True):
    truth=copy.deepcopy(project)
    truth['body']['drag_scale']=k
    result=run_project(truth)
    apex=next(e['time_s'] for e in result['flight']['events'] if e['event']=='apogee')
    time=np.arange(-2,apex+2.5,.04)
    samples=result['flight']['samples']
    height=np.interp(time,[s['time_s'] for s in samples],[s['altitude_m'] for s in samples],left=0.)
    noise=np.random.default_rng(seed).normal(0,.08,len(time))
    measured=height+noise
    if spike:
        measured[np.argmin(abs(time-(apex+.5)))]+=800
    rows=[{'time_s':float(t+2), 'altitude_m':float(h+300.)} for t,h in zip(time,measured)]
    return {'source_name':'synthetic_known_k.csv','source_sha256':hashlib.sha256(json.dumps(rows).encode()).hexdigest(),
            'samples':rows,'time_column':'time_s','altitude_column':'altitude_m','time_unit':'s','altitude_unit':'m'}


class AltimeterTests(unittest.TestCase):
    def test_explicit_columns_units_and_bom(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'altimeter.csv'
            path.write_text('clock,height_ft\n0,0\n100,1\n200,2\n',encoding='utf-8-sig')
            record=read_altimeter(path,'clock','height_ft',time_unit='ms')
            self.assertAlmostEqual(record['samples'][-1]['time_s'],.2)
            self.assertAlmostEqual(record['samples'][-1]['altitude_m'],.6096)
            self.assertEqual(len(record['source_sha256']),64)

    def test_ambiguous_units_invalid_numbers_and_nonmonotonic_time_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'bad.csv'
            for text in ['time_s,altitude_m\n0,0\n1,nan\n2,3\n',
                         'time_s,altitude_m\n0,0\n1,2\n1,3\n',
                         'time_s,time_ms,altitude_m\n0,0,0\n1,1000,2\n2,2000,3\n']:
                path.write_text(text)
                with self.assertRaises(ProjectError):
                    read_altimeter(path)

    def test_median_filter_removes_ejection_spike_and_detects_launch(self):
        record=synthetic_record(default_project())
        aligned=align_altimeter(record)
        self.assertLess(abs(aligned['detected_launch_time_s']-2),.25)
        self.assertGreater(max(s['raw_altitude_m'] for s in aligned['samples']),600)
        self.assertLess(aligned['measured_apogee_m'],300)
        self.assertEqual(record['samples'][0]['time_s'],0.)

    def test_truncated_ascent_cannot_claim_an_apogee(self):
        record={'samples':[{'time_s':i,'altitude_m':i*i} for i in range(12)]}
        with self.assertRaises(ProjectError):
            align_altimeter(record,launch_time_s=0,altitude_offset_m=0)


class CalibrationTests(unittest.TestCase):
    def test_brent_recovers_known_scale_with_noise_and_ejection_spike(self):
        p=default_project()
        result=fit_drag_scale(p,synthetic_record(p),launch_time_s=2,altitude_offset_m=300)
        self.assertAlmostEqual(result['project']['body']['drag_scale'],1.35,delta=.015)
        self.assertEqual(result['project']['body']['drag_coefficient'],.5)
        self.assertEqual(result['project']['body']['drag_model'],'constant')
        self.assertLess(abs(result['calibration']['metrics']['apogee_difference_m']),.05)
        self.assertEqual(p['body']['drag_scale'],1.)
        envelope=result['project']['flight_calibration']['flight_envelope']
        self.assertAlmostEqual(envelope['max_mach'],result['flight']['summary']['max_mach'])
        from rocket.calibration import project_signature
        signature=project_signature(result['project'])
        result['project']['site_rules']['name']='不同场地'
        self.assertEqual(project_signature(result['project']),signature)

    def test_weighted_curve_fit_recovers_scale_without_moving_apogee_in_time(self):
        p=default_project()
        result=fit_drag_scale(p,synthetic_record(p,k=.8,seed=17),method='curve',
                             launch_time_s=2,altitude_offset_m=300)
        self.assertAlmostEqual(result['project']['body']['drag_scale'],.8,delta=.02)
        self.assertLess(result['calibration']['metrics']['ascent_rmse_m'],.2)
        self.assertEqual(result['calibration']['record']['launch_time_s'],2.)

    def test_preserved_data_can_be_refitted_with_a_different_drag_model(self):
        p=default_project()
        first=fit_drag_scale(p,synthetic_record(p),launch_time_s=2,altitude_offset_m=300)
        upgraded=copy.deepcopy(first['project'])
        upgraded['body']['drag_model']='geometry'
        again=fit_drag_scale(upgraded,first['calibration']['raw_record'],launch_time_s=2,altitude_offset_m=300)
        self.assertEqual(again['calibration']['drag_model'],'geometry')
        self.assertEqual(first['calibration']['raw_record'],again['calibration']['raw_record'])
        self.assertLess(abs(again['calibration']['metrics']['apogee_difference_m']),.05)

    def test_held_out_prediction_does_not_refit_b(self):
        p=default_project()
        result=fit_drag_scale(p,synthetic_record(p,seed=9),launch_time_s=2,altitude_offset_m=300)
        prediction=validate_transfer(result['project'],synthetic_record(p,seed=39),launch_time_s=2,altitude_offset_m=300)
        self.assertFalse(prediction['fitted'])
        self.assertEqual(prediction['k'],result['project']['body']['drag_scale'])
        self.assertLess(abs(prediction['metrics']['apogee_difference_m']),.5)

    def test_project_roundtrip_retains_calibration_and_changed_input_invalidates_it(self):
        p=default_project()
        result=fit_drag_scale(p,synthetic_record(p),launch_time_s=2,altitude_offset_m=300)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'calibrated.json'
            save_project(result['project'],path)
            loaded=load_project(path)
        repeated=run_project(loaded)
        self.assertIn('calibration',repeated)
        loaded['body']['parts'][0]['mass_kg']*=1.1
        stale=run_project(loaded)
        self.assertNotIn('calibration',stale)
        self.assertTrue(any('重新验证' in warning for warning in stale['warnings']))

    def test_unreachable_peak_and_cancellation_are_explicit_failures(self):
        p=default_project()
        record=synthetic_record(p)
        for row in record['samples']:
            row['altitude_m']=300+10*(row['altitude_m']-300)
        with self.assertRaises(ProjectError):
            fit_drag_scale(p,record,launch_time_s=2,altitude_offset_m=300)
        stop=threading.Event();stop.set()
        with self.assertRaises(ProjectError):
            fit_drag_scale(p,synthetic_record(p),cancel=stop)

    def test_two_flight_leave_one_out_excludes_each_validation_record(self):
        p=default_project()
        records=[synthetic_record(p,seed=11),synthetic_record(p,seed=31)]
        rows=leave_one_out([{'project':p,'record':r,'launch_time_s':2,'altitude_offset_m':300} for r in records])
        self.assertEqual(len(rows),2)
        for row in rows:
            self.assertNotIn(row['held_out_sha256'],row['training_sha256'])
            self.assertFalse(row['fitted'])
            self.assertAlmostEqual(row['k'],1.35,delta=.02)
            self.assertLess(abs(row['metrics']['apogee_difference_m']),.5)

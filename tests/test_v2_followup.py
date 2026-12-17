"""Post-review diagnostic contracts, kept separate from frozen qualification."""
import copy
import unittest

import numpy as np

from rocket.notice_rates import band, by_angle, BANDS, display, flags, from_landings
from tools.v2_entry_perturbation import DRAWS, NORM, perturbations, distribution
from tools.v2_invariants import fixture
from tools.v2_startup_series import classify


class NoticeTests(unittest.TestCase):
    def test_breaks_are_unrounded_and_lower_inclusive(self):
        self.assertEqual([band(a) for a in (0,12,15,20,25,30,40,None)],list(BANDS))
        self.assertEqual(band(11.9999999),BANDS[0])
        self.assertEqual(band(180),BANDS[-2])
        for bad in (None,-1,181,float('nan'),float('inf')):
            self.assertEqual(band(bad),BANDS[-1])

    def test_partial_comparisons_count_true_positives_once_and_preserve_unknowns(self):
        off = dict(height_warning=False,position_warning=False)
        on = dict(height_warning=True,position_warning=True)
        self.assertIsNone(flags(dict(profile=off))['any'])
        self.assertIs(flags(dict(damping=on))['any'],True)
        self.assertIs(flags(dict(profile=off,damping=off))['any'],False)
        groups = by_angle([(3.,dict(profile=on,damping=on)),(3.,dict(damping=off)),
                           (None,dict(profile=off,damping=off)),(None,{})])
        self.assertEqual(groups[0]['n'],4)
        self.assertEqual(groups[0]['damping_height']['assessed'],3)
        self.assertEqual(groups[0]['profile_height']['assessed'],2)
        self.assertEqual(groups[0]['any'],dict(assessed=2,unassessed=2,hits=1,rate=.5))
        self.assertEqual(groups[-1]['band'],BANDS[-1])
        self.assertEqual(groups[1]['any']['hits'],1)
        self.assertEqual(display(from_landings([{'assessment':None}])[0]['any']),'未评估')
        self.assertEqual(display(by_angle([])[0]['any']),'未评估')


class NumericChecks(unittest.TestCase):
    def test_all_gust_inputs_change_only_profile_and_gust_flag(self):
        for i in (0,3,13,17,23,98,933,999):
            expected = copy.deepcopy(fixture(i))
            expected['wind']['gust_enabled']=True
            expected['attitude']['physics']='standard'
            self.assertEqual(fixture(i,'standard-gust'),expected)
        with self.assertRaises(ValueError):
            fixture(1,'invalid')

    def test_shocks_are_repeatable_by_fixture_and_direction(self):
        x = perturbations(933)
        self.assertEqual(x.shape,(DRAWS,3))
        np.testing.assert_allclose(np.linalg.norm(x,axis=1),NORM,rtol=1e-14,atol=0)
        self.assertTrue(np.array_equal(x,perturbations(933)))
        self.assertFalse(np.array_equal(x,perturbations(3)))
        self.assertEqual(distribution([.001,.0010001,.0009])['exceed'],1)

    def test_post_boot_label_requires_new_boot_and_same_install(self):
        run = dict(host_install_sha256='host',app_sha256='app',input_sha256='input',
                   launcher='open',method='viewable',boot_epoch_s=12,end_epoch_s=16)
        self.assertIn('unverified',classify(run,None))
        with self.assertRaises(ValueError):
            classify(run,run)
        with self.assertRaises(ValueError):
            classify(dict(run,boot_epoch_s=18,app_sha256='other'),run)
        self.assertIn('after_new_boot',classify(dict(run,boot_epoch_s=18),run))

class ExchangeEvidence(unittest.TestCase):
    def test_perturbed_positions_are_nested_in_original_cases(self):
        from tools.v2_audit import ARCHIVE,read
        from tools.v2_entry_perturbation import summarize
        from tools.v2_parity import read as table
        folder=ARCHIVE.parent/'v2_diagnostics'/'followup'
        x,y=read(folder,'fp_arm'),read(folder,'fp_x86')
        self.assertEqual([x['arch'],y['arch']],['arm64','x86_64'])
        self.assertEqual([x['extension_used'],y['extension_used']],[0,0])
        saved=read(folder,'perturbation')
        observed=summarize(x,y,table(folder/'fp_arm.csv'),table(folder.parent/'arch_control.csv'))
        self.assertEqual(observed['zero_controls'],90)
        for metric in ('horizontal_m','time_s'):
            for group in ('cross','same'):
                for key,n in observed[metric][group].items():
                    self.assertAlmostEqual(n,saved[metric][group][key])
        self.assertEqual(observed['horizontal_m']['same']['n'],90*32)
        self.assertEqual(observed['horizontal_m']['cross']['exceed'],53)
        self.assertLess(observed['horizontal_m']['exceed_delta_95_pp'][1],0)
        self.assertEqual(observed['horizontal_m']['cross_passed_mean_exceed'],0.)

    def test_clock_exchange_requires_a_deployed_chute(self):
        from tools.v2_audit import ARCHIVE,read
        from tools.v2_parity import read as table
        folder=ARCHIVE.parent/'v2_diagnostics'/'followup'
        a=table(folder/'transfer.csv')
        b=table(folder/'transfer_unaligned.csv')
        self.assertTrue(read(folder,'transfer')['phase_aligned'])
        self.assertEqual(len(a),720)
        for fixed,original in zip(a,b,strict=True):
            self.assertEqual(fixed['index'],original['index'])
            if fixed['clock_position_velocity'][0]=='0':
                self.assertEqual(fixed,original)
        all_state=[r for r in a if r['clock_position_velocity']=='111']
        self.assertEqual(len(all_state),90)
        self.assertEqual(sum(float(r['vs_other_m'])>.001 for r in all_state),11)
        worst=next(r for r in all_state if r['index']=='933')
        self.assertEqual((worst['steps'],worst['exact_end']),('220','True'))
        self.assertAlmostEqual(float(worst['vs_native_m']),1.96800518,places=7)

    def test_acceleration_control_preserves_timestamps_and_coordinates(self):
        from tools.v2_audit import ARCHIVE,read
        from tools.v2_parity import read as table
        folder=ARCHIVE.parent/'v2_diagnostics'/'followup'
        totals=read(folder,'step_trace')
        rows=table(folder/'step_trace.csv')
        self.assertEqual(len(rows),90)
        self.assertEqual(sum(int(r['states']) for r in rows),totals['states'])
        self.assertEqual(sum(int(r['accel_unequal']) for r in rows),totals['mismatch']['accel']['states'])
        self.assertEqual(sum(totals['sources'].values()),totals['mismatch']['accel']['states'])
        self.assertEqual(totals['sources']['accel_unexplained'],0)
        self.assertTrue(all(r['forced_identical']=='True' for r in rows))
        self.assertTrue(all(r['mass_unequal']==r['cda_unequal']=='0' for r in rows))

class StrictStepRegression(unittest.TestCase):
    def test_compatibility_ballistic_descent_221(self):
        from unittest.mock import patch
        from rocket import kernel
        from tools.v2_invariants import check
        import math

        solve=kernel.solve_ivp
        stages=[]
        def trace(fun,span,y,**kwargs):
            stages.append((span[0],kwargs['rtol'],kwargs['atol']))
            return solve(fun,span,y,**kwargs)
        with patch.object(kernel,'solve_ivp',trace):
            row=check(221,detailed=True)
        self.assertEqual(row['order'],'ignition/liftoff/rail_exit/burnout/apogee/landing')
        self.assertEqual(row['status'],'landed')
        self.assertAlmostEqual(row['apogee_m'],212.63919779305067,delta=.001)
        self.assertAlmostEqual(row['time_s'],14.474514664108758,delta=.001)
        self.assertLessEqual(math.hypot(row['east_m']+15.547664989553686,
                                        row['north_m']-44.91318730333745),.001)
        self.assertEqual(stages[-1][1:],(1.e-10,1.e-12))
        self.assertTrue(all((rel,ab)==(1.e-7,1.e-9) for t,rel,ab in stages if t<stages[-1][0]))
        for index in (204,220,223):  # standard without/with recovery and compatibility with recovery
            stages.clear()
            with patch.object(kernel,'solve_ivp',trace):
                check(index,detailed=True)
            self.assertTrue(stages)
            self.assertTrue(all((rel,ab)==(1.e-7,1.e-9) for _,rel,ab in stages))

    def test_rejected_step_is_strictly_smaller_or_fails_closed(self):
        from rocket.kernel import _refine_step
        from rocket.project import ProjectError
        self.assertEqual(_refine_step(.01,.008,0),.008)
        self.assertEqual(_refine_step(.008,.008,1),.004)
        self.assertEqual(_refine_step(.008,.009,1),.004)
        with self.assertRaises(ProjectError):
            _refine_step(.01,.009,16)
        with self.assertRaises(ProjectError):
            _refine_step(.01,0.,0)

    def test_index_444_must_complete_even_if_lsoda_exceeds_its_requested_step(self):
        # Bound the integration count even if the historic loop comes back.
        from unittest.mock import patch
        from rocket import kernel
        from tools.v2_invariants import check
        solve = kernel.solve_ivp
        attempts = []
        def count(*args,**kwargs):
            attempts.append(kwargs['max_step'])
            self.assertLess(len(attempts),60)
            return solve(*args,**kwargs)
        with patch.object(kernel,'solve_ivp',count):
            row = check(444,detailed=True,profile='standard-gust')
        self.assertEqual(row['status'],'landed')
        self.assertEqual(row['order'],'ignition/liftoff/rail_exit/burnout/apogee/deployment/landing')
        self.assertAlmostEqual(row['apogee_m'],207.50730,delta=.001)
        self.assertAlmostEqual(row['time_s'],48.04225,delta=.001)

    def test_original_hash_is_preserved_and_release_checks_live_source(self):
        from tools.v2_audit import read_locked, source_changes
        from tools.rules_dataset import ROOT
        from hashlib import sha256
        protocol,_,_ = read_locked()
        code = ROOT/'rocket/kernel.py'
        archived=ROOT/'validation/v2_diagnostics/followup/original/kernel.py.txt'
        expected=protocol['files']['rocket/kernel.py']
        self.assertEqual(sha256(archived.read_bytes().replace(b'\r\n',b'\n')).hexdigest(),expected)
        self.assertNotEqual(sha256(code.read_bytes().replace(b'\r\n',b'\n')).hexdigest(),expected)
        self.assertEqual(source_changes(protocol),['rocket/kernel.py'])

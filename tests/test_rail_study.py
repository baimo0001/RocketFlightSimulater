import unittest
import numpy as np


class RailStudy(unittest.TestCase):
    def test_controlled_experiment(self):
        from collections import Counter
        from tools.rail_study import cases, study_properties, stream_seed, stage_of
        initial, grid, gust = map(cases, ('repeat','grid','gust'))
        self.assertEqual(len(initial), 10)
        self.assertEqual(Counter(e['kind'] for e in grid),dict(main=250, geometry=40, tilt=20))
        self.assertEqual(len(gust), 100)
        self.assertEqual(Counter(map(stage_of,grid)),dict(zero=50,corners=4,main=196,slices=60))
        self.assertEqual(len({e['id'] for e in initial+grid+gust}), 420)
        self.assertEqual(sum(e['excess'] for e in initial),5)
        for e in initial:
            self.assertTrue(e['project']['wind']['gust_enabled'])
            self.assertIn('east_wind=', study_properties(e))
        for e in grid:
            p = e['project']
            self.assertEqual(e['seed'],stream_seed(int(e['configuration'][-2:]),0,1))
            self.assertFalse(p['wind']['gust_enabled'])
            self.assertEqual(p['wind']['shear_exponent'],0.)
            self.assertEqual(p['launch']['rail_tilt_deg'],5. if e['kind']=='tilt' else 0.)
            self.assertEqual(p['body']['drag_model'],'geometry' if e['kind']=='geometry' else 'constant')
            self.assertEqual(p['attitude']['mode'],'B')
        self.assertEqual(len({(e['configuration'],e['seed']) for e in gust}),25)
        from unittest.mock import patch
        with patch('tools.rail_study.verified_gust',return_value={'scale':1.}):
            self.assertIn('pink_seed=',study_properties(gust[0]))

    def test_downwind_is_signed_guarded_and_separate_from_vector_label(self):
        from tools.rail_study import differences
        ref = dict(apogee_m=100.,east_m=0.,north_m=-100.)
        d = differences(98.,3.,-80.,ref,0.)
        self.assertAlmostEqual(d['bias_pct'],-20.)
        self.assertAlmostEqual(d['height_bias_pct'],-2.)
        self.assertGreater(d['vector_error_m'],20.)
        self.assertTrue(d['landing_10'])
        self.assertIsNone(differences(98.,3.,-80.,ref,90.)['bias_pct'])
        self.assertIsNone(differences(98.,3.,-80.,ref,180.)['bias_pct'])

    def test_a1_a2_fail_on_one_excess(self):
        from tools.rail_comparison import gate
        zero = [dict(height_bias_pct=-1.,vector_error_m=2.) for _ in range(50)]
        self.assertTrue(gate('zero',zero))
        zero[-1]['vector_error_m'] = 2.001
        self.assertFalse(gate('zero',zero))
        corners = [dict(exit_dv_pct=3.,exit_dt_pct=-3.) for _ in range(4)]
        self.assertTrue(gate('corners',corners))
        corners[0]['exit_dt_pct'] = -3.01
        self.assertFalse(gate('corners',corners))

    def test_random_intercept_preserves_sign_and_recovers_exponent(self):
        from tools.rail_analysis import fit_power
        x=np.tile(np.arange(1.,21.)*2,(10,1))
        y=2.0-15*(x/30.)**2+np.arange(10)[:,None]+np.random.default_rng(10).normal(0,.15,x.shape)
        result=fit_power(x,y)
        self.assertAlmostEqual(result['power'],2.,delta=.025)
        self.assertGreater(result['between_sd'],2.)
        self.assertLess(result['slope'],0.)


    def test_standardized_gust_stream_is_reused_only_within_seed(self):
        from tools.rail_gust import gust_models
        from tools.rail_study import cases, stream_seed
        gust=cases('gust')
        samples=[]
        for speed in (4,8):
            for rail in (.4,3.):
                e=next(r for r in gust if r['number']==1 and r['replicate']==2 and
                       r['project']['wind']['speed_m_s']==speed and r['project']['launch']['rail_length_m']==rail)
                m=gust_models(dict(e,tau_s=.5)).wind
                samples.append(np.array(m.gusts)/speed)
        np.testing.assert_allclose(samples[1:],np.stack([samples[0]]*3),atol=1.e-15)
        self.assertEqual(len(set(stream_seed(1,j,p) for j in range(5) for p in (1,2,3))),15)

    def test_auc_uses_one_shared_resample_and_half_credit_for_ties(self):
        from tools.rail_metrics import auc_comparison
        y=np.array([True,True,False,False])
        s=np.array([1.,.5,.5,0.])
        m=auc_comparison(y,{'angle':s,'v3':s},resamples=100)
        self.assertEqual(m['angle']['auc'],.875)
        self.assertEqual(m['v3_minus_angle']['ci95'],[0.,0.])

    def test_archived_paired_phases_and_self_replay(self):
        from tools.rail_analysis import read,main_rows
        from tools.rail_phases import INTERVALS
        grid=main_rows()
        cf={r['id']:r for r in read('cross')}
        self.assertEqual({r['id'] for r in grid},set(cf))
        for r in grid:
            if not r['wind_m_s']:
                self.assertIsNone(r['along_pct'])
                for k in ('apogee_m','east_m','north_m'):
                    self.assertAlmostEqual(r[k],cf[r['id']][k],places=8)
        phases=read('phases')
        self.assertEqual(len(phases),500)
        for r in phases:
            self.assertAlmostEqual(sum(r[k+'_m'] for k in INTERVALS)+r['rail_exit_cum_m'],r['total_m'],places=8)
        self.assertTrue(all(abs(r['app_self_error_m'])<.01 for r in read('descent')))
        rows=[r for r in read('replay') if r['variant']=='self']
        self.assertEqual(len(rows),12*201)
        self.assertLess(max(r['self_position_delta_m'] for r in rows),.01)

    def test_frozen_auc_and_sources(self):
        import tempfile
        from pathlib import Path
        from tools.rail_metrics import holdout
        with tempfile.TemporaryDirectory() as td:
            m=holdout(Path(td))
        self.assertEqual(m['all']['n'],60)
        self.assertEqual(m['assessed']['n'],58)
        self.assertAlmostEqual(m['all']['angle']['auc'],854/900)
        self.assertAlmostEqual(m['all']['v3']['auc'],895/900)


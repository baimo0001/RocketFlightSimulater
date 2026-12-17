import unittest
from pathlib import Path
import numpy as np

DATA=Path(__file__).resolve().parents[1]/'examples/end_to_end'


class StatisticalReview(unittest.TestCase):
    def test_table_2_and_components(self):
        from rocket.calibration import fit_drag_scale
        from rocket.project import load_project
        from rocket.measurements import read_altimeter
        from rocket.thrust_import import read_hx711_curve
        p=load_project(DATA/'project_A.json')
        p['motor']['curve']=read_hx711_curve(DATA/'hx711_synthetic.csv',segment='1',zero_force_n=.25,threshold_n=.1)['curve']
        record=read_altimeter(DATA/'altimeter_A.csv')
        scales=[]
        for step in (.05,.1,.25,.5,1.,2.):
            p['solver']['output_step_s']=step
            c=fit_drag_scale(p,record,k_bounds=(.2,3.),method='curve',
                             launch_time_s=2.,altitude_offset_m=100.)['calibration']
            scales.append(c['fitted_k'])
            self.assertGreater(c['height_noise_mad_m'],0)
            self.assertGreater(c['k_std'],0)
            self.assertEqual(set(c['k_std_components']),{'measurement','apogee','mass_factor','thrust_factor','cg_shift_m'})
            self.assertLess(c['k_ci95'][0],1.3)
            self.assertGreater(c['k_ci95'][1],1.3)
        self.assertLess(np.ptp(scales),.0001)

    def test_resolution_floor(self):
        from rocket.uncertainty import estimate_noise
        from rocket.project import ProjectError
        h=np.arange(20.)
        with self.assertRaises(ProjectError):estimate_noise(h,h,0.)
        self.assertAlmostEqual(estimate_noise(h,h,.1)['sigma_m'],.1/np.sqrt(12))

    def test_noise_and_intervals(self):
        from tools.statistical_review import noise_trials
        for row in noise_trials():
            self.assertEqual(row['trials'],500)
            self.assertLess(abs(row['relative_bias']),.20,row)
            self.assertTrue(.93<=row['coverage']<=.97,row)

    def test_loo_distances_and_rank(self):
        from rocket.dispersion_stats import prediction_ellipse
        x=np.random.default_rng(20261213).normal(size=(48,2))
        d=[]
        for i,pt in enumerate(x):
            rest=np.delete(x,i,axis=0)
            dx=pt-rest.mean(axis=0)
            d.append(dx@np.linalg.solve(np.cov(rest.T),dx))
        ell=prediction_ellipse(x)
        self.assertEqual(ell['order'],47)
        self.assertAlmostEqual(ell['threshold_squared'],sorted(d)[46],places=10)
        self.assertAlmostEqual(prediction_ellipse(x,'gaussian')['threshold_squared'],6.6745,delta=.01)
        self.assertFalse(prediction_ellipse(x[:10])['predictive'])

    def test_4096_independent_samples(self):
        from tools.statistical_review import ellipse_trials
        rows=ellipse_trials()
        for kind in ('gaussian','split'):
            self.assertTrue(.945<=rows[kind]['coverage']<=.955,rows[kind])
        # This is a literal reproduction of the proposed order statistic.
        # Record its failed acceptance gate independently of the two controls.
        self.assertAlmostEqual(rows['loo']['coverage'],.965069,delta=.001)
        self.assertFalse(rows['loo']['accepted'])

    def test_physical_draws_preserve_configured_limits(self):
        from rocket.dispersion import draw_parameter
        for distribution in ('normal','uniform'):
            spec=dict(mean=1.,sigma=.05,distribution=distribution,lower=.999,upper=1.002)
            samples=draw_parameter(spec,np.random.default_rng(15),512)
            self.assertTrue(np.all((samples>=spec['lower']) & (samples<=spec['upper'])))
            self.assertGreater(np.ptp(samples),.002)


    def test_tree_invariance_and_group_constraint(self):
        from tools.error_warning_fit import fit_tree,FEATURES
        x=np.zeros((40,len(FEATURES)))
        x[:,FEATURES.index('minimum_static_margin_cal')]=2.
        x[:,FEATURES.index('rail_exit_alpha_deg')]=np.arange(40)//4+.05
        groups=np.arange(40)%4
        t=fit_tree(x,np.arange(40)>=20,groups,min_groups=3)
        self.assertIn('feature',t['tree'])
        self.assertEqual(t,fit_tree(x+np.random.default_rng(5).uniform(-1e-12,1e-12,x.shape),
                                    np.arange(40)>=20,groups,min_groups=3))
        t=fit_tree(x,np.arange(40)>=20,np.arange(40)//10,min_groups=3)
        self.assertNotIn('feature',t['tree'])

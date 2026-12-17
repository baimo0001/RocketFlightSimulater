import unittest
import numpy as np


class RiskReview(unittest.TestCase):
    def test_grouped_and_monotone(self):
        from tools.fit_review import grouped,fit,decide
        rng=np.random.default_rng(9)
        g=np.repeat(np.arange(7),8)
        x=rng.normal(size=(56,4))
        y=x[:,0]+x[:,1]-x[:,2]>0.
        out=grouped(x,y,g)
        flip=np.where(g==3,~y,y)
        check=grouped(x,flip,g)
        np.testing.assert_allclose(out['score'][g==3],check['score'][g==3],rtol=0,atol=0)
        np.testing.assert_equal(out['warning'][g==3],check['warning'][g==3])
        fit1=fit(x,y)
        self.assertGreaterEqual(min(fit1['weights']),0.)
        self.assertIsNone(decide([False]*3,[.5,.4,.9])[0])

    def test_unassessed_is_never_low(self):
        from rocket.risk import evaluate
        self.assertEqual(evaluate({},dict(bounds={},models={}))['state'],'unassessed')

    def test_risk_layers(self):
        from rocket.dispersion_stats import summarize_trials
        rows=[dict(valid=True,status='landed',east_m=float(i),north_m=float(i%3),
                   inputs={},error=None,deployment_altitude_m=None) for i in range(24)]
        for i,r in enumerate(rows):
            r['assessment']=dict(model_valid=True,launch_flags=[],attitude_mode='B',error_risk=('low','high','unassessed')[i%3],
                                 calibration_state='outside' if i<9 else 'inside')
        summary=summarize_trials(rows,dict(trials=24,risk_zones=[]))
        self.assertEqual(summary['layers']['numerical'],24)
        self.assertEqual(summary['layers']['in_scope'],24)
        self.assertEqual(summary['layers']['error_risk']['unassessed'],8)
        self.assertEqual(summary['layers']['calibration']['outside'],9)
        self.assertEqual(summary['low_risk']['count'],8)
        self.assertEqual(summary['all_landings']['count'],24)


    def test_nested_high_precision_threshold(self):
        from tools.fit_review import decide
        # The largest positive set above 90% precision may include false
        # alarms below the notice threshold. Retain a nested operating point.
        warning,hard=decide([True]*10+[False],np.arange(11,0,-1))
        self.assertIsNotNone(hard)
        self.assertGreaterEqual(hard,warning)


    def test_severity_bound_to_independent_evidence(self):
        from rocket.risk import frozen_rules,severity_evidence,risk_rows
        from tools.acceptance_review import evidence
        rules=frozen_rules()
        proof=severity_evidence(rules['sha256'])
        self.assertEqual(proof,evidence())
        self.assertIsNone(severity_evidence('wrong_version'))
        risk=dict(state='high',outputs={k:dict(probability=.999,warning=True,exceeded=True)
                                        for k in rules['models']})
        a,b=risk_rows(risk,'B')
        self.assertEqual((a['severity'],b['severity']),('warning','fail'))
        self.assertFalse(a['exclusion_enabled'] or b['exclusion_enabled'])

    def test_ci_rejects_worse_rates(self):
        from tools.check_review import enforce
        baseline={'recall':.95,'false_positive_rate':.08}
        enforce(dict(recall=.96,false_positive_rate=.07),baseline)
        for update in ({'recall':.94},{'false_positive_rate':.081},{'recall':None}):
            with self.assertRaises(AssertionError):enforce({**baseline,**update},baseline)

    def test_frozen_case_runtime_and_eligibility(self):
        from tools.validation_design import load
        from tools.fit_review import read,DEST
        from rocket.risk import evaluate,frozen_rules
        from rocket.kernel import integrate_flight
        from rocket.motor import build_motor
        rows=read(DEST/'development.csv')
        frozen=frozen_rules()
        data=load('development')
        for name in ('low','high'):
            i=next(i for i,r in enumerate(rows) if evaluate(r,frozen)['state']==name)
            p=data[i]['project']
            a=integrate_flight(p,build_motor(p),retain_samples=False)['assessment']
            self.assertEqual(a['error_risk'],name)
            self.assertTrue(a['model_valid'])
            for k,v in evaluate(rows[i],frozen)['outputs'].items():
                self.assertAlmostEqual(a['risk']['outputs'][k]['probability'],v['probability'],delta=1.e-5)

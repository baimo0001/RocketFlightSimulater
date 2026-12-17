"""Contracts for the packaged offline check, migration and bounded streaming."""
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import numpy as np
from rocket.dispersion import (run_dispersion, validate_config, sample_inputs,
    merged_parameters, draw_parameter, _sample_rows)
from rocket.model_sensitivity import pair, summary_lines
from rocket.ork_import import motor_search_paths
from rocket.platform_check import cases, compare, REFERENCE_SHA256
from rocket.project import ProjectError, default_project, load_project, save_project

V16 = Path(__file__).parent/'fixtures/v16'


class DeliveryTests(unittest.TestCase):
    def test_portable_plot_cache(self):
        from tools.bundle_fonts import generate
        from rocket.plot_fonts import seed
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            template=generate(folder/'bundle')
            data=json.loads(template.read_bytes())
            for entry in data['ttflist']+data['afmlist']:
                path=Path(entry['fname'])
                self.assertEqual(path.parts[0],'fonts')
                self.assertNotIn('..',path.parts)
            seed(template.parent,folder)
            saved=folder/template.name
            self.assertEqual(saved.read_bytes(),template.read_bytes())
            saved.write_text('existing',encoding='utf8')
            seed(template.parent,folder)
            self.assertEqual(saved.read_text(),'existing')

    def test_old_installation(self):
        old = V16/'project.json'
        original = old.read_bytes()
        p = load_project(old)
        self.assertEqual(p['schema_version'],3)
        self.assertEqual(p['attitude']['mode'],'fixed')
        self.assertEqual(p['solver']['method'],'RK45')
        self.assertEqual(p['motor']['curve'],json.loads(original)['motor']['curve'])
        config = json.loads((V16/'dispersion.json').read_bytes())
        p['montecarlo'] = validate_config(config)
        self.assertEqual({k:p['montecarlo'][k] for k in config}, config)
        with tempfile.TemporaryDirectory() as directory, patch.object(Path,'home',return_value=Path(directory)):
            out = Path(directory)/'new.json'
            save_project(p,out)
            self.assertEqual(load_project(out),p)
            prior = Path(directory)/'Documents/NebulaRocket/motors'
            prior.mkdir(parents=True)
            self.assertIn(prior, motor_search_paths(out))
            self.assertEqual(motor_search_paths(out)[0].parent.name,'RocketFlightSimulator')
        self.assertEqual(original,old.read_bytes())

    def test_reference_includes_real_444(self):
        from tools.platform_reference import reference
        self.assertEqual(hashlib.sha256(reference()).hexdigest(),REFERENCE_SHA256)
        rows=cases()['cases']
        self.assertEqual(len({r['index'] for r in rows}),100)
        self.assertEqual(rows[44]['index'],444)
        self.assertTrue(all(r['project']['wind']['gust_enabled'] for r in rows))

    def test_platform_distance_and_event_order(self):
        f=dict(events=[dict(event='a'),dict(event='b')],status='landed',
               summary=dict(apogee_m=123.,flight_time_s=9.),east_m=.0008,north_m=.0008)
        ref=dict(order='a/b',status='landed',east_m=0.,north_m=0.,apogee_m=123.,time_s=9.)
        self.assertGreater(compare(f,ref)['horizontal_m'],.001)
        f['events'].reverse()
        with self.assertRaises(ValueError):
            compare(f,ref)

    def test_sensitivity_visible_below_threshold(self):
        def f(x):
            return dict(status='landed',summary={'apogee_m':50.},east_m=x,north_m=0.)
        pairs=dict(profile=pair(f(100),f(103.8)),damping=pair(f(0),f(.1)))
        self.assertFalse(pairs['profile']['position_warning'])
        self.assertIsNone(pairs['damping']['distance_pct'])
        text='\n'.join(summary_lines(dict(risk=dict(state='low',pairs=pairs))))
        for word in ('3.8%','基准距离接近零','未触发','0.1 m'):
            self.assertIn(word,text)

    def test_chunks_preserve_pre_streaming_rng(self):
        n=1031
        c=validate_config(dict(trials=n,seed=988, damping_uncertainty=True,
            parameters=[dict(name='mass_factor',distribution='uniform',mean=1.,sigma=.05,lower=.01,upper=5.)]))
        def stream(key):
            tag=int.from_bytes(hashlib.sha256(key.encode()).digest()[:8],'big')
            return np.random.default_rng(np.random.SeedSequence([c['seed'],tag]))
        cols={s['name']:draw_parameter(s,stream(s['name']),n) for s in merged_parameters(c)}
        one_shot=_sample_rows(cols,stream('gust_seed').integers(0,2**32,n,dtype=np.uint32),
                              stream('aero_damping').integers(0,2,n))
        self.assertEqual(sample_inputs(c),list(one_shot))

    def test_stream_order_and_limits(self):
        p=default_project()
        c=dict(trials=5,seed=123,workers=2,auto_stop=False)
        expected=run_dispersion(p,c)
        records=[]
        streamed=run_dispersion(p,c,trial_sink=records.append)
        self.assertEqual(records,expected['trials'])
        self.assertNotIn('trials',streamed)
        self.assertEqual(streamed['completed'],5)
        with self.assertRaises(ProjectError):
            run_dispersion(p,dict(c,trials=20001))
        with self.assertRaises(ProjectError):
            run_dispersion(p,dict(c,auto_stop=True),trial_sink=records.append)
        cancel=threading.Event()
        cancel.set()
        self.assertEqual(run_dispersion(p,dict(c,trials=50000),cancel=cancel,
                                        trial_sink=records.append)['completed'],0)
        self.assertEqual(len(records),5)

    def test_cli_refuses_overwrite(self):
        import app
        with tempfile.TemporaryDirectory() as directory:
            dst=Path(directory)/'saved.jsonl'
            dst.write_text('keep')
            args=['app.py','--monte-carlo','3','--trials-jsonl',str(dst)]
            with patch('sys.argv',args):
                self.assertEqual(app.main(),1)
            self.assertEqual(dst.read_text(),'keep')

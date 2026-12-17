"""Validate saved cross-build measurements, never recalibrate the gates."""
from collections import Counter
import math
import unittest

import numpy as np

from tools.v2_arch_probe import fixed_mesh, summarize
from tools.v2_audit import ARCHIVE,read
from tools.v2_parity import read as table
from tools.v2_revised_checks import report

DATA = ARCHIVE.parent/'v2_diagnostics'


class ArchitectureEvidence(unittest.TestCase):
    def test_same_binary_and_distinct_architectures_are_separate(self):
        folder = DATA/'parity'
        data = report(folder/'rosetta1.csv', folder/'rosetta2.csv', ARCHIVE/'arm64_1000.csv')
        saved = read(DATA,'rosetta')
        for k in data['maximum']:
            self.assertAlmostEqual(data['maximum'][k],saved['maximum'][k])
        for k in data.keys()-{'maximum'}:
            self.assertEqual(data[k],saved[k],k)
        self.assertTrue(data['same_build_exact'])
        self.assertEqual(data['same_build_rows'],1000)
        self.assertFalse(data['revised_pass'])
        self.assertEqual(Counter(k for i,k in data['violations']),{'horizontal_m':53,'time_s':38})
        self.assertEqual({i%10 for i,k in data['violations']},{3})

    def test_diagnostic_slice_preserves_every_observation(self):
        raw=table(DATA/'arch_control.csv')
        values=[]
        for r in raw:
            values.append({k:(v=='True' if k in ('has_segment','wind_equal') else
                v if k=='status' else int(v) if k=='index' else float(v) if v else None)
                for k,v in r.items()})
        self.assertEqual([r['index'] for r in values],list(range(3,1000,10)))
        analysis=summarize(values)
        recorded=read(DATA,'arch_control')
        for k,v in analysis.items():
            self.assertEqual(v,recorded[k],k)
        self.assertEqual(analysis['with_segment'],90)
        self.assertEqual(analysis['original_m']['n'],95)
        self.assertEqual(analysis['fixed50_m']['over_1e_3'],0)
        self.assertEqual(analysis['fixed25_m']['over_1e_3'],0)
        failed=[r for r in values if (r['original_m'] or 0)>.001]
        self.assertEqual({r['index'] for r in failed},{i for i,_ in read(DATA,'rosetta')['violations']})
        self.assertEqual(sum(r['wind_equal'] for r in failed),50)
        self.assertTrue(all(r['first_mesh_difference_s'] is not None for r in failed))
        self.assertGreater(analysis['arm_50_vs_25_m']['maximum'],.29)

    def test_grid_control_preserves_constant_acceleration_and_interpolates_end(self):
        def rhs(t,y):
            return [*y[3:6],0.,0.,-2.]
        state=np.array([0.,0.,2.,2.,-1.,0.])
        for step in (.05,.025):
            x,y,t=fixed_mesh(rhs,3.,8.,state,step)
            self.assertAlmostEqual(t,3+math.sqrt(2.))
            self.assertAlmostEqual(x,2*math.sqrt(2.))
            self.assertAlmostEqual(y,-math.sqrt(2.))
        self.assertEqual(list(state),[0.,0.,2.,2.,-1.,0.])

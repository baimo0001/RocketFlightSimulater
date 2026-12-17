"""Algebra, independent switch checks and cached end-to-end experiment invariants."""
import csv
import json
import math
import os
from pathlib import Path

import numpy as np
import pytest

from rocket.attitude import AngularLoads
from rocket.dynamics import FlightDynamics
from rocket.models import build_models
from rocket.motor import build_motor
from tools.rail_factorial import (CODES,MatchedLoads,compatibility,gate_factor,pitch_damp)
from tools.rail_factorial_summary import full_contrast


def test_gate_is_open_at_boundaries():
    assert gate_factor(.04,math.pi/4)==1
    assert gate_factor(.05,.9)==1
    assert gate_factor(.025,.9)==.25


def test_pitch_rate_direction_limit_and_zero():
    assert pitch_damp(4.,2.,4.,3.,.001)==1.
    assert pitch_damp(4.,-2.,4.,.3,2.)==-.3
    assert pitch_damp(4.,-2.,4.,.3,.000999)==0.
    assert pitch_damp(4.,0.,0.,.3,0.)==0.
    assert pitch_damp(4.,2.,4.,-.2,.2)==0.


def test_fin_angle_replacement_uses_its_own_arm():
    a=AngularLoads(((2.,.1),(5.,.7)),10.,.45)
    for angle in (0.,.08,math.radians(20),.87,2.):
        old=a.load(angle,.5,.6)
        assert MatchedLoads(a,False).load(angle,.5,.6)==old
        new=MatchedLoads(a,True).load(angle,.5,.6)
        extra=5*(min(angle,math.radians(20))-math.sin(angle)*math.cos(angle))
        np.testing.assert_allclose(np.subtract(new,old),[0.,extra,.1*extra],atol=1.e-14)


def test_contrast_averages_pairs_with_interactions():
    d,f,m=np.array([[int(i) for i in c] for c in CODES]).T
    y=7+2*d+3*f+4*m+8*d*f+5*d*f*m
    assert full_contrast(y,'D')==7.25
    assert full_contrast(y,'DF')==10.5
    assert full_contrast(y,'DFM')==5
    assert full_contrast(y,'M')==5.25
    assert compatibility('000',100.) is FlightDynamics


@pytest.fixture(scope='module')
def output():
    folder=os.environ.get('FACTORIAL_REPORT')
    if not folder:pytest.skip('Optional cached study')
    return Path(folder)


def test_mass_log_validation(output):
    j=json.loads((output/'质量与惯量校验.json').read_text())
    assert (j['verification_runs'],j['verification_states'],j['window'])==(38,29340,150313)
    assert j['test']['iy_abs_kgm2']<1e-16
    assert j['archive']['window_iy_abs_pct']<1.e-6
    assert j['archive']['initial_rebuild_mass_abs_kg']<5.e-13
    assert j['archive']['cg_rebuild_log_mm']<1.e-10


def test_direct_rhs_switch_isolation(output):
    ex=os.environ.get('RAIL_EXPERIMENT')
    if not ex:pytest.skip('Local inputs not found')
    key='main_01_04_8'
    with (output/'质量与惯量逐工况.csv').open(encoding='utf-8-sig') as f:
        k=float(next(r for r in csv.DictReader(f) if r['id']==key)['or_multiplier'])
    p=json.loads((Path(ex)/'archive/inputs'/(key+'_cross.json')).read_text())
    motor=build_motor(p)
    # Frozen synthetic state, no flight simulation. Relative velocity in x-z plane.
    obj={c:compatibility(c,k)(p,motor,{},build_models(p),(0.,0.,1.),{}) for c in CODES}
    ve,vn,_=obj['000'].models.wind.velocity(0.,(0.,0.,0.))
    y=[0.,0.,2.,ve+8.,vn,6.,0.,0.,1.,0.,.5,0.]
    rec={c:fd.evaluate(.4,y,False,True) for c,fd in obj.items()}
    for c in CODES[:4]:
        ref=rec[c]
        switched=rec['1'+c[1:]]
        np.testing.assert_array_equal(ref['derivative'][:9],switched['derivative'][:9])
        qsd=ref['q']*obj[c].area*p['body']['diameter_m']
        torque=switched['pitch_moment_nm']-qsd*k*(.5/10.)**2
        assert switched['derivative'][10]==pytest.approx(torque/ref['mass'].inertia_kg_m2)
    assert rec['001']['cn']<rec['000']['cn']
    assert rec['011']['cn']-rec['001']['cn']==pytest.approx(rec['010']['cn']-rec['000']['cn'])
    for fd in obj.values():fd.deployments['primary']=.35
    assert len({fd.evaluate(.4,y) for fd in obj.values()})==1
    assert p['attitude']['pitch_damping_factor']==p['attitude']['jet_damping_factor']==1.


def test_factorial_grid_and_claims(output):
    with (output/'全因子1600次.csv').open(encoding='utf-8-sig') as f:
        rows=list(csv.DictReader(f))
    data={(r['id'],r['mode'][-3:]):r for r in rows}
    keys={k for k,c in data}
    assert len(data)==len(rows)==1600 and len(keys)==200
    assert all((key,c) in data for key in keys for c in CODES)
    assert all(float(data[k,'000']['vs_existing_cross_m'])==0. for k in keys)
    assert all(float(r['rotation_step_fraction'])<=.05 for r in rows)
    def good(r):return float(r['vector_pct'])<=1. and abs(float(r['height_bias_pct']))<=1.
    assert sum(good(data[k,'111']) for k in keys)==154
    assert sum(good(data[k,'111']) for k in keys if float(data[k,'111']['alpha_exit_deg'])<20)==115
    assert all(float(data[k,'111']['abs_pct'])>float(data[k,'110']['abs_pct'])
               for k in keys if float(data[k,'111']['alpha_exit_deg'])>=45)


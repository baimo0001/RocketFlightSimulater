"""Run the self-contained tests or set FULL_REVIEW to verify a local archive."""
import csv
import os
from pathlib import Path
import math
from statistics import median
import numpy as np
import pytest

from tools.rail_full_stages import E,events,loc
from tools.rail_full_compare import rms
from tools.rail_complement_summary import read


def test_bracketing_uses_half_second_not_absolute_time():
    t=events([.23,1.50,6.,6.5,35.])
    x=np.array([0.,.23,.729,.731,1.4995,1.5005,6.,6.5,35.])
    a=np.stack([x]*6,axis=1)
    b,gaps=loc(a,t)
    np.testing.assert_allclose(b[:,0],[.23,.73,1.5,6.,6.5,35.])
    np.testing.assert_allclose(gaps,[0,.002,.001,0,0,0])


def test_reject_interpolation_through_missing_events():
    x=np.array([0.,.23,.73,1.5,6.5,35.])
    with pytest.raises(ValueError):
        loc(np.stack([x]*6,axis=1),events([.23,1.5,6.,6.5,35.]))


def test_subtract_before_rms():
    a=np.array([-1.,2.])
    b=np.array([1.,2.])
    w=np.array([.25,.75])
    assert rms(a-b,w)==pytest.approx(1.)
    assert rms(a,w)==rms(b,w)


@pytest.fixture(scope='module')
def out():
    if 'FULL_REVIEW' not in os.environ:pytest.skip('Requires the read-only study tables')
    return Path(os.environ['FULL_REVIEW'])


def test_event_bookkeeping(out):
    data=read(out/'事件与阶段逐组.csv')
    assert len(data)==len({r['id'] for r in data})==200
    assert sum(int(r['fail']) for r in data)==46
    for r in data:
        for key in ('app','ref'):
            assert min(np.diff([float(r[e+'_'+key+'_s']) for e in E]))>0
        for e in E:
            d=float(r[e+'_app_m'])-float(r[e+'_ref_m'])
            assert d==pytest.approx(float(r[e+'_cum_m']),abs=1.e-9)
            assert float(r[e+'_cum_pp'])==pytest.approx(100*d/float(r['ref_radius_m']),abs=1.e-9)
        assert sum(float(r[e+'_incr_m']) for e in E)==pytest.approx(float(r['land_cum_m']),abs=1.e-10)
    g=[r for r in data if int(r['fail']) and not int(r['tumble'])]
    assert len(g)==45 and len(set(r['config'] for r in g))==10
    assert all(abs(float(r['apogee_incr_m']))==max(abs(float(r[e+'_incr_m'])) for e in E) for r in g)
    assert median(float(r['apogee_cum_m'])/float(r['land_cum_m']) for r in g)==pytest.approx(.99157916)
    assert all(float(r['half_dv_ms'])<0 and float(r['apogee_cum_pp'])< -1. for r in g)


def test_tumble_intersection(out):
    x=read(out/'翻滚清单.csv')
    z=[r for r in x if int(r['tumble'])]
    assert len(z)==8 and set(r['config'] for r in z)=={'54'}
    assert [r['id'] for r in z if int(r['fail'])]==['main_54_15_8']
    assert all(float(r['peak_s'])<float(r['tumble_s'])<float(r['deploy_due_s']) for r in z)
    assert max(float(r['regular_max_ms']) for r in x)<2.000001
    assert max(float(r['before_recovery_max_ms']) for r in x)==pytest.approx(194.224365)


def test_state_origins_and_observability(out):
    w=read(out/'窗口逐组.csv')
    for a in w:
        if a['source']=='APP':assert not a['delta_damp_rms']
        elif a['or_source']=='events' and a['window']=='near':assert not a['delta_cm_rms']
    early=[a for a in w if a['source']=='OR' and a['window']=='early']
    assert len(early)==200 and sum(int(a['n']) for a in early)==150313
    bad=[a for a in early if int(a['fail']) and not int(a['tumble'])]
    assert len(bad)==45 and all(float(r['m_nose_mNm_rms'])>float(r['m_other_mNm_rms']) for r in bad)
    assert median(float(r['m_static_mNm_rms']) for r in bad)==pytest.approx(4.7667497)
    z=read(out/'同状态校验.csv')
    assert sum(int(r['app_gate_coast'])>0 for r in z)==104
    assert all(int(r['app_low'])>0 for r in z)
    assert max(float(r['max_closure']) for r in z)<1e-7
    assert max(float(r['or_cm_perturb_max']) for r in z)<.000501
    assert max(float(r['app_cm_log_max']) for r in z)<1.e-10
    assert sum(int(r['below_damp_nonzero']) for r in z)==0


def test_two_point_mixture(out):
    data=read(out/'阻尼等权分歧.csv')
    assert len(data)==len({(r['id'],r['F'],r['M']) for r in data})==800
    for r in data:
        a,b=float(r['original_pct']),float(r['reference_pct'])
        assert float(r['half_gap_pp'])==pytest.approx(abs(a-b)/2)
        assert float(r['mid_pct'])==pytest.approx((a+b)/2)
        assert float(r['sigma_form_m'])**2==pytest.approx(float(r['between_ee_m2'])+float(r['between_nn_m2']))
    low=[float(r['half_gap_pp']) for r in data if r['F']==r['M']=='1' and float(r['alpha_exit_deg'])<20.]
    assert len(low)==115 and np.mean(low)==pytest.approx(2.0067326)


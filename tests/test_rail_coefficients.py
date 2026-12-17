"""No flight integration. Optional checks consume only the archived state review."""
import os
from pathlib import Path

import numpy as np
import pytest

from tools.rail_coefficients import aligned, input_projection, safe_ratio
from tools.rail_coefficient_report import aggregate, metrics, read_results, time_rms, checks


def test_signed_ratio_preserves_negative_denominator_and_masks_zeros():
    x=safe_ratio(np.ones(5),np.array([0.,-.05,.049,.05,np.nan]),.05)
    np.testing.assert_equal(x,np.array([np.nan,-20.,np.nan,20.,np.nan]))


def test_equal_configuration_weight_and_valid_count():
    a=np.array([0.,0.,0.,0.,0.,1.])
    cs=[{'config':'a'}, {'config':'a'}, {'config':'b'}]
    x=dict(alpha_deg=a,case_idx=np.array([0,0,0,1,2,2]))
    rows,_=aggregate(x,cs,dict(r=np.array([1.,1.,np.nan,5.,9.,np.nan])),[0,1,2],True)
    assert rows[0]['r']==6 and rows[0]['r_states']==4
    assert rows[0]['r_cases']==3 and rows[0]['r_cfg']==2
    assert rows[1]['n_states']==1 and rows[1]['r_cfg']==0 and np.isnan(rows[1]['r'])


def test_time_matching_excludes_release_without_interpolating(tmp_path):
    t=np.r_[.25,.2506,.2506+np.arange(1,750)*.002,1.75,1.751]
    b=np.zeros((len(t),17))
    b[:,0]=t
    b[0,4]=np.nan
    a=b[:,:14].copy()
    a[0,13]=1
    for p,values in [('states.csv',a),('rail.csv',b)]:
        np.savetxt(tmp_path/p,values,delimiter=',',header='fields')
    aa,bb=aligned(tmp_path,.25)
    assert aa[0,0]==.2506 and bb[-1,0]==1.75
    a[8,0]+=1.e-8
    np.savetxt(tmp_path/'states.csv',a,delimiter=',',header='fields')
    with pytest.raises(ValueError,match='time'):
        aligned(tmp_path,.25)


def test_plane_projection_sign_and_wind():
    a=np.zeros((2,14))
    a[:,6]=3.
    a[:,9]=1.
    a[:,11]=[2.,-1.]
    speed,alpha,normal,omega=input_projection(a,[-4.,0.,0.])
    np.testing.assert_allclose(speed,5.)
    np.testing.assert_allclose(alpha,np.arctan2(4.,3.))
    np.testing.assert_allclose(normal,4.)
    np.testing.assert_allclose(omega,[2.,-1.])


@pytest.fixture(scope='module')
def archive():
    path=os.environ.get('RAIL_COEFFICIENT_CACHE')
    if not path:
        pytest.skip('No local coefficient archive supplied')
    x,cs,_=read_results(Path(path))
    return x,cs


def test_archived_ledger(archive):
    x,cs=archive
    assert len(cs)==200 and len(x['case_idx'])==150313
    assert np.min(x['tau_s'])>0 and np.max(x['tau_s'])<=1.5+1.e-10
    np.testing.assert_allclose(np.bincount(x['case_idx'],weights=x['weight_s']),1.5,rtol=0,atol=1.e-12)
    assert max(c['rate_sign_bad'] for c in cs)==0
    assert max(c['cn_sum_check'] for c in cs)<5.e-12
    assert max(c['cg_diff_mm'] for c in cs)<4.2e-6
    assert np.max(abs(x['or_cm_log']+x['or_damp']-x['or_cm_static']))<.0005


def test_component_identities_and_cp_convention(archive):
    x,_=archive
    for prefix in ('base','cross','or'):
        fin='or' if prefix=='or' else 'app'
        np.testing.assert_allclose(x[prefix+'_body_cm']+x[fin+'_fin_cm'],x[prefix+'_cm_static'],atol=1.e-11,rtol=0)
        np.testing.assert_allclose(x[prefix+'_body_cn']+x[fin+'_fin_cn'],x[prefix+'_cn'],atol=1.e-11,rtol=0)
    sel=(x['alpha_deg']<=20)&np.isfinite(x['or_cp_eff_m'])
    assert abs(x['or_cp_eff_m'][sel]-x['or_cp_log_m'][sel]).max()<1.e-10
    sel=(x['alpha_deg']>20)
    assert sel.sum()==3577 and np.min(x['or_cp_eff_m'][sel]-x['or_cp_log_m'][sel])<-.05
    # No difference in damping at matched states.
    np.testing.assert_allclose(x['cross_cm_net']-x['base_cm_net'],x['cross_cm_static']-x['base_cm_static'],atol=1.e-13)
    gate=(x['alpha_deg']>45)&(x['mach']<.05)
    assert gate.sum()==66
    ratio=metrics(x)['lift']
    assert np.nanmax(abs(ratio[~gate]-1))<.000076 and np.nanmin(ratio[gate])>2.29


def test_rms_sensitivity_and_sign_counts(archive):
    x,cs=archive
    summaries,cases=time_rms(x,cs)
    low=summaries[0]
    assert low['n_cases']==low['resolved_damp_over_static']==low['powered_damp_over_static']==57
    assert low['damp_over_logged']==low['damp_over_static']==57
    assert low['net_smaller']==50 and low['aero_over_ref']==57
    sig=checks(x,cases)
    assert (sig['n_opposite_25_30'],sig['n_25_30_mask'],sig['opposite_cases'])==(392,953,33)
    assert (sig['n_flip_cp'],sig['n_cp_mask'])==(1490,3485)
    # Sensitivity to time weights. Use an unweighted RMS on exactly these records.
    scale=x['q_pa']*x['diameter_m']**3*np.pi/4
    for j,c in enumerate(cs):
        if c['exit_proxy_deg']>=12:
            continue
        m=x['case_idx']==j
        assert np.linalg.norm(((x['app_damp_total']-x['or_damp'])*scale)[m]) > np.linalg.norm(
            ((x['cross_cm_static']-x['or_cm_static'])*scale)[m])


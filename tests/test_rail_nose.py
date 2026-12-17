"""Fourth compatibility switch, isolated algebra, cache and experiment invariants."""
import json,math,os
from pathlib import Path
import numpy as np
import pytest
from rocket.models import build_models
from rocket.motor import build_motor
from tools.rail_nose import variant,SPLIT
from tools.rail_factorial import CODES,compatibility
from tools.rail_nose_effects import split,difference,CELLS
from tools.rail_nose_gyro import increment
from tools.rail_nose_events import read,verified

def test_difference_sign_and_scale():
    y={c:7+2*int(c[-1])+3*int(c[1])*int(c[-1]) for c in CELLS}
    assert difference(y,'FN')==3 and difference(y,'N')==3.5
    assert difference(y,'DFMN')==0
    z=split(4,3,0,-2)
    assert z['joint']==-6 and z['aero_order_avg']==-4.5 and z['remove_jet_order_avg']==-1.5

def test_gyro_roll_is_not_axis_change():
    t=np.linspace(0,1,101)
    rot=increment(t,np.tile([0,180,0],(101,1)),.5,.5,1,'deg/s')
    assert rot['net_rotation_deg']==pytest.approx(180)
    assert rot['axis_change_deg']==pytest.approx(0)
    assert increment(t,np.zeros((101,3)),.5,1,1,'rad/s') is None

def test_invalid_switch_rejected():
    for c in ('1112','101','0111+J','1111-J'):
        with pytest.raises(ValueError):variant(c,1.)

@pytest.fixture
def fixture():
    if 'RAIL_EXPERIMENT' not in os.environ:pytest.skip('matched project required')
    p=json.loads((Path(os.environ['RAIL_EXPERIMENT'])/'archive/inputs/main_01_04_8_cross.json').read_text())
    def make(cls):return cls(p,build_motor(p),{},build_models(p),(0.,0.,1.),{})
    return p,make

def test_nose_arm_preserves_other_terms(fixture):
    p,make=fixture
    for c in CODES:
        orig=make(compatibility(c,200.))
        off=make(variant(c+'0',200.));on=make(variant(c+'1',200.))
        for deg in [0,.01,1,19.99,20,29,45,60,89,90,91,125,170,180]:
            a=math.radians(deg)
            for obj in (orig,off,on):obj.aero.coeffs(.031,10000.,a)
            x=off.angular.load(a,.4,.5);y=on.angular.load(a,.4,.5)
            assert x==orig.angular.load(a,.4,.5) and x[0]==y[0]
            delta=2*math.sin(a)*(1-math.cos(a))
            assert y[1]-x[1]==pytest.approx(delta,abs=1e-13)
            assert y[2]-x[2]==pytest.approx(delta*(on.aero.components[0][1]-.5),abs=1e-13)
    p['body']['transition_length_m']=.1
    with pytest.raises(ValueError):make(variant('1111',200.))

def test_jet_and_deployment(fixture):
    p,make=fixture
    tests={c:make(variant(c,210.)) for c in (*CELLS,*SPLIT)}
    ve,vn,_=tests['0000'].models.wind.velocity(0.,(0.,0.,0.))
    state=[0.,0.,2.,ve+8.,vn,6.,0.,0.,1.,0.,.5,0.]
    dr={c:fd.evaluate(.4,state) for c,fd in tests.items()}
    for fm in ('000','111'):
        a,b,c,d=['0'+fm,'0'+fm+'-J','1'+fm+'+J','1'+fm]
        assert dr[a][:9]==dr[b][:9]==dr[c][:9]==dr[d][:9]
        assert dr[b][10]-dr[a][10]==pytest.approx(dr[d][10]-dr[c][10])
        assert dr[b][10]>dr[a][10]
    for fd in tests.values():fd.deployments['primary']=.25
    assert len({fd.evaluate(.4,state) for fd in tests.values()})==1
    assert p['attitude']['jet_damping_factor']==p['attitude']['pitch_damping_factor']==1.

@pytest.fixture(scope='module')
def out():
    if 'NOUT' not in os.environ:pytest.skip('requires experiment artifacts')
    return Path(os.environ['NOUT'])

def test_static_check(out):
    rows=read(out/'同状态校验.csv')
    assert len(rows)==200
    assert max(float(r[c]) for c in ['n_only_cn_max','n_only_cm_max','n_only_ca_max'] for r in rows)<1e-11
    assert sum(int(r['ref_states']) for r in rows)==405704
    assert sum(int(r['app_states']) for r in rows)==138713
    assert max(float(r['max_closure']) for r in rows)<5e-9
    z={(r['source'],r['band']):r for r in read(out/'瞬时攻角与窗口逐点统计.csv')}
    assert int(z['APP','coast_gate']['n'])==5371 and int(z['APP','coast_gate']['n_cases'])==104
    for k,n in [('OR',1259),('APP',1559)]:
        assert int(z[k,'over90']['n'])==n
        assert float(z[k,'all']['delta_cp_cal_max'])<.0085

def test_trajectories(out):
    rows=read(out/'开关N前后200组.csv')
    assert len(rows)==len(set(r['id'] for r in rows))==200
    assert sum(int(r['tumble']) for r in rows)==8
    old=[r for r in rows if int(r['fail']) and not int(r['tumble'])]
    assert len(old)==45 and sum(int(r['fail']) for r in rows)==46
    assert all(float(r['new_vector_pct'])<=1 and abs(float(r['new_height_pct']))<=1 for r in rows)
    assert sum(float(r['new_land_cum_pp'])>0 for r in rows)==200
    assert sum(float(r['new_vector_pct'])>float(r['vector_pct']) for r in rows)==133
    assert np.median([float(r['new_half_dv_ms']) for r in old])==pytest.approx(.003584,abs=1.e-6)
    assert max(abs(float(r['new_half_dv_ms'])) for r in old)<.022

def test_design_coverage(out):
    rows=read(out/'四因子3200组.csv')
    assert len(rows)==len(set((r['id'],r['mode']) for r in rows))==3200
    assert set(r['mode'][5:] for r in rows)==set(CELLS)
    for table,n in [('四项全开200组',200),('其余七格1400组',1400),('阻尼拆分800组',800),('横流关闭对照800组',800)]:
        z=verified(out/(table+'.csv'))
        assert len(z)==n and max(float(x['rotation_step_fraction']) for x in z)<=.05
        assert all(np.all(np.diff([float(x['t_'+e]) for e in ('exit','burnout','apogee','deploy','land')])>0) for x in z)

def test_matched_deployment(out):
    z=read(out/'同开伞状态回放200组.csv')
    assert len(z)==200 and sum(float(r['matched_start_pp'])>0 for r in z)==195
    for r in z:
        assert sum(float(r[k]) for k in ['before_deploy_pp','matched_start_pp','entry_state_pp'])==pytest.approx(float(r['landing_pp']))
        assert float(r['descent_pp'])>0
        assert abs(float(r['app_self_error_m']))<1e-6


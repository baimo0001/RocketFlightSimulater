"""Offline controls for the 100 gust fixtures from the mixed synthetic suite.

Rebuild each native extension with floating-point contraction disabled before
capture. No score, holdout or project settings are modified. For the native
capture, change *only* the last segment's initial 3-D position, on copies.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import platform
from unittest.mock import patch

import numpy as np
import scipy

from rocket import accelerator, recovery23
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from tools.rules_dataset import digest, write_json
from tools.v2_arch_probe import check_case
from tools.v2_invariants import fixture
from tools.v2_parity import read as read_csv
from tools.v2_validation import write_table

DRAWS = 32
SEED = 2026121703
NORM = 4.e-7
TOL = .001


def perturbations(i):
    rng = np.random.default_rng(np.random.SeedSequence([SEED,i,314]))
    z = rng.standard_normal((DRAWS,3))
    return z * (NORM/np.linalg.norm(z,axis=1))[:,None]


def capture_case(i, apply):
    p = fixture(i)
    original,bind = recovery23.descent,accelerator.bind
    row = dict(index=i,project_hash=digest(p),entry=None,fast=None,zero=None,moves=[])
    assert p['wind']['gust_enabled'] and p['attitude']['physics']=='openrocket23'

    def observe_bind(*args):
        result = bind(*args)
        row['fast']=result is not None
        return result

    def observe(rhs,start,end,state,names,check):
        if row['entry'] is not None:
            raise ValueError('Multiple final segments')
        row['entry']=[start]+state[:6].tolist()
        ref=original(rhs,start,end,state,names,check)
        if not apply:
            return ref
        for j,delta in enumerate(perturbations(i)):
            shifted=state.copy()
            shifted[:3]+=delta
            trial=original(rhs,start,end,shifted,names,check)
            if not trial.t_events[names.index('landing')]:
                raise ValueError('Missing terminal event')
            row['moves'].append(dict(index=i,draw=j,dx_m=float(delta[0]),dy_m=float(delta[1]),
                dz_m=float(delta[2]),realized_m=math.dist(state[:3],shifted[:3]),
                horizontal_m=math.dist(trial.y[:2,-1],ref.y[:2,-1]),
                time_s=abs(float(trial.t[-1]-ref.t[-1])),
                base_steps=ref.nfev,steps=trial.nfev))
        zero=original(rhs,start,end,state.copy(),names,check)
        row['zero']=zero.t.tobytes()==ref.t.tobytes() and zero.y.tobytes()==ref.y.tobytes()
        if not row['zero']:raise ValueError('Zero control moved')
        return ref

    with patch.object(accelerator,'bind',observe_bind), patch.object(recovery23,'descent',observe):
        f=integrate_flight(p,build_motor(p),environment={'skip_risk':True},retain_samples=True)
    row.update(status=f['status'],end=[f['east_m'],f['north_m'],f['summary']['flight_time_s']])
    if row['fast'] is not False:raise ValueError('Unexpected numerical backend')
    return row


def capture(out,table,apply,workers):
    if out.exists():raise FileExistsError(out)
    cases=[i for i in range(1000) if fixture(i)['wind']['gust_enabled']]
    assert len(cases)==100
    src=read_csv(table)
    assert len(src)==1000
    data=[]
    with ProcessPoolExecutor(workers) as pool:
        for row in pool.map(capture_case,cases,[apply]*len(cases)):
            check_case(row,src)
            data.append(row)
            if len(data)%10==0:print('Cases',len(data),flush=True)
    moves=[m for r in data for m in r.pop('moves')]
    if apply:
        if len(moves)!=90*DRAWS:raise ValueError('Wrong draw count')
        write_table(out.with_suffix('.csv'),moves)
    extension=Path(accelerator.__file__).with_name('_point'+__import__('sysconfig').get_config_var('EXT_SUFFIX'))
    write_json(out,dict(arch=platform.machine(),python=platform.python_version(),numpy=np.__version__,
        scipy=scipy.__version__,native_extension=hashlib.sha256(extension.read_bytes()).hexdigest(),
        prior_table=hashlib.sha256(table.read_bytes()).hexdigest(),n=len(data),draws=DRAWS if apply else 0,
        amplitude_m=NORM if apply else None,seed=SEED if apply else None,
        extension_used=sum(r['fast'] for r in data),original_outputs_reproduced=True,rows=data))


def distribution(values):
    a=np.asarray(values).ravel()
    return dict(n=len(a),exceed=int((a>TOL).sum()),fraction=float((a>TOL).mean()),
        median=float(np.median(a)),p90=float(np.percentile(a,90)),
        p95=float(np.percentile(a,95)),maximum=float(a.max()))


def interval(values):
    return np.percentile(values,[2.5,97.5]).tolist()


def summarize(native,translated,moves,old):
    aa=native['rows']
    bb=translated['rows']
    assert [a['index'] for a in aa]==[b['index'] for b in bb]==[int(r['index']) for r in old]==list(range(3,1000,10))
    assert native['extension_used']==translated['extension_used']==0
    assert native['draws']==DRAWS and not translated['draws']
    prior={int(r['index']):r for r in old}
    indices=[]
    entrance=[]
    for a,b in zip(aa,bb,strict=True):
        assert a['project_hash']==b['project_hash'] and a['status']==b['status']
        x,y=a['entry'],b['entry']
        assert (x is None)==(y is None)
        if x is None:continue
        i=a['index']
        assert a['zero'] and b['zero'] is None
        indices.append(i)
        delta=math.dist(x[1:4],y[1:4])
        assert math.isclose(delta,float(prior[i]['initial_position_m']),abs_tol=1e-15)
        entrance.append(delta)
    assert len(indices)==90
    assert [(int(r['index']),int(r['draw'])) for r in moves]==[(i,j) for i in indices for j in range(DRAWS)]
    assert all(abs(float(r['realized_m'])-NORM)<1.e-12 for r in moves)
    results=dict(post_hoc=True,seed=SEED,norm_m=NORM,draws=DRAWS,n_cases=len(indices),
        zero_controls=sum(a['zero'] is True for a in aa),position_delta_after_rebuild=distribution(entrance),
        bootstrap='10,000 paired fixture resamples with all directions kept within fixture',
        interpretation='diagnostic only, no equivalence margin')
    rng=np.random.default_rng(np.random.SeedSequence([SEED,55]))
    blocks=rng.integers(len(indices),size=(10000,len(indices)))
    samples=rng.integers(DRAWS,size=blocks.shape)
    for k,m in [('horizontal_m','original_m'),('time_s','original_s')]:
        a=np.array([float(prior[i][m]) for i in indices])
        b=np.array([float(r[k]) for r in moves]).reshape(len(indices),DRAWS)
        assert np.isfinite(a).all() and np.isfinite(b).all()
        diffs=(b>TOL).mean(axis=1)-(a>TOL)
        x=(a>TOL)
        z=(b>TOL).mean(axis=1)
        case_matched=b[np.arange(len(indices)),samples]
        flat=b.ravel()
        grid=np.unique(np.r_[a,flat])
        ks=np.max(np.abs(np.searchsorted(np.sort(a),grid,side='right')/a.size-
                     np.searchsorted(np.sort(flat),grid,side='right')/flat.size))
        results[k]=dict(cross=distribution(a),same=distribution(flat),
            exceed_delta_pp=100*float(diffs.mean()),
            exceed_delta_95_pp=interval(100*diffs[blocks].mean(axis=1)),
            cdf_max_gap=float(ks),maximum_one_per_case_95=interval(case_matched.max(axis=1)),
            cross_failed_mean_exceed=float(z[x].mean()) if x.any() else None,
            cross_passed_mean_exceed=float(z[~x].mean()) if (~x).any() else None,
            exact_same_exceed_set_draws=int(np.sum(np.all((b>TOL)==x[:,None],axis=0))))
    return results


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--workers',type=int,default=2)
    parser.add_argument('--perturb',action='store_true')
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--capture',type=Path)
    mode.add_argument('--summarize',type=Path,nargs=3,metavar=('ARM','X86','ORIGINAL_CSV'))
    args=parser.parse_args()
    if args.capture:
        capture(args.output,args.capture,args.perturb,args.workers)
    else:
        native,translated,old=args.summarize
        read=lambda p:json.loads(p.read_text(encoding='utf-8'))
        write_json(args.output,summarize(read(native),read(translated),read_csv(native.with_suffix('.csv')),read_csv(old)))


if __name__=='__main__':main()

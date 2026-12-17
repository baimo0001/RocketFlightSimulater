"""A0–A3 checks and signed mixed-effects dose response. No risk-model fitting."""
import argparse
import csv
from itertools import product
import json
from pathlib import Path

import numpy as np
from scipy.optimize import minimize
from scipy.stats import spearmanr

from tools.rail_study import STUDY, RAILS, WINDS, SOURCES
from tools.rail_comparison import gate
from tools.review_features import table


def read(name, root=STUDY):
    def convert(value):
        if value=='': return None
        if value in ('True','False'): return value=='True'
        try: return float(value)
        except ValueError: return value
    with (root/(name+'.csv')).open() as f:
        return [{k:convert(v) for k,v in r.items()} for r in csv.DictReader(f)]


def main_rows(root=STUDY):
    rows = []
    for name in ('zero','corners','main'):
        batch = read(name,root)
        if not gate(name,batch):
            raise ValueError(('Failed gate',name))
        rows.extend(batch)
    expected = set(product(('holdout_'+s for s in SOURCES), RAILS, WINDS))
    if {(r['source'],r['rail_m'],r['wind_m_s']) for r in rows}!=expected or len(rows)!=250:
        raise ValueError('Incomplete or repeated factorial grid')
    return sorted(rows,key=lambda r:r['id'])


def fit_power(degrees, y, fixed=None):
    """Profile ML for y=a+b*(angle/30)^p+u_configuration+e on a balanced grid.
    Separate the group-mean direction (variance ratio 1+n*tau²/sigma²)
    from within-group contrasts. Retain signed responses, including zeros.
    """
    if y.shape!=degrees.shape or np.any(degrees<=0) or not np.isfinite(y).all():
        raise ValueError('Need positive angles and finite signed responses in all groups')
    groups,n = y.shape
    logx = np.log(degrees/30.)
    yc = y-y.mean()
    ym = yc.mean(axis=1,keepdims=True)
    def profile(params, report=False):
        p,log_ratio = params
        w = np.exp(-log_ratio)
        x = np.exp(logx*p)
        xc = x-x.mean()
        xm = xc.mean(axis=1,keepdims=True)
        xw = xc-(1-w)*xm
        slope = np.sum(xw*yc)/np.sum(xw*xc)
        residual = yc-slope*xc
        rm = ym-slope*xm
        weighted = residual-(1-w)*rm
        sigma2 = np.sum(weighted*residual)/y.size
        likelihood = .5*(groups*log_ratio+y.size*np.log(sigma2))
        if report:
            return dict(power=float(p),slope=float(slope),intercept=float(y.mean()-slope*x.mean()),
                        between_sd=float(np.sqrt(sigma2*(1/w-1)/n)),within_sd=float(np.sqrt(sigma2)),
                        loglik_without_constant=float(-likelihood))
        return likelihood,np.array([-slope*np.sum(weighted*x*logx)/sigma2,
                                     .5*(groups-w*n*np.sum(rm**2)/sigma2)])
    bounds = [(.05,8.) if fixed is None else (fixed,fixed),(0.,18.)]
    result = minimize(profile,[2. if fixed is None else fixed,1.],method='L-BFGS-B',
                      bounds=bounds,jac=True,options=dict(ftol=1.e-12,maxls=60))
    if not result.success: raise ValueError(result.message)
    return profile(result.x,True)


def dose(rows, resamples=3000):
    nonzero = [r for r in rows if r['wind_m_s']>0]
    if len(nonzero)!=200 or any(r['along_pct'] is None for r in nonzero):
        raise ValueError('Expected all 200 windy references to clear the denominator guard')
    ordered = sorted(nonzero,key=lambda r:(r['configuration'],r['wind_m_s'],r['rail_m']))
    def grid(k):
        return np.array([r[k] for r in ordered]).reshape(10,20)
    x, y = grid('proxy_deg'),grid('along_pct')
    result = fit_power(x,y)
    quadratic = fit_power(x,y,2.)
    rng = np.random.default_rng(np.random.SeedSequence([20261214,0,91]))
    powers = [fit_power(x[i],y[i])['power'] for i in rng.integers(0,len(x),(resamples,len(x)))]
    leave = [fit_power(np.delete(x,i,0),np.delete(y,i,0))['power'] for i in range(10)]
    delta = np.diff(y.reshape(10,4,5),axis=2)
    wind_delta = np.diff(y.reshape(10,4,5),axis=1)
    result.update(ci95=np.percentile(powers,[2.5,97.5]).tolist(),resamples=resamples,
                  leave_one_range=[min(leave),max(leave)],quadratic=quadratic,
                  rail_monotone=int((delta>=0.).all(axis=2).sum()),
                  rail_non_decreasing_1pp=int((delta>=-1).all(axis=2).sum()),
                  rail_reversals=int((delta<0).sum()),max_reverse_pp=float(max(0,-delta.min())),
                  wind_monotone=int((wind_delta<=0.).all(axis=1).sum()),
                  wind_reversals=int((wind_delta>0).sum()),
                  rho=float(spearmanr(x.ravel(),y.ravel()).statistic),
                  positive=int((y>0).sum()),minimum_reference_m=float(grid('reference_radius_m').min()),
                  proxy_max_difference_deg=float(abs(x-grid('exit_alpha_deg')).max()))
    return result


def maximum(rows,k):
    r = max(rows,key=lambda r:abs(r[k]))
    return dict(value=abs(r[k]),id=r['id'])


def analyze(root=STUDY, resamples=3000):
    repeat = read('repeat',root)
    if not gate('repeat',repeat): raise ValueError('Failed A0')
    rows = main_rows(root)
    zero = read('zero',root)
    corners = read('corners',root)
    a0 = {k:maximum(repeat,k) for k in ('app_repeat_m','ref_repeat_m','app_repeat_height_pct','ref_repeat_height_pct')}
    a1 = {k:maximum(zero,k) for k in ('height_bias_pct','vector_error_m')}
    a2 = {name:{k:maximum(group,k) for k in ('exit_dv_pct','exit_dt_pct','pitch_delta_deg','exact_dv_pct')}
          for name,group in (('corners',corners),('grid',rows))}
    if a2['grid']['exit_dt_pct']['value']>3 or a2['grid']['exit_dv_pct']['value']>3:
        raise ValueError('Failed expanded A2')
    a3 = dose(rows,resamples)
    summary = dict(A0=a0,A1=a1,A2=a2,A3=a3)
    (root/'A0-A3.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n')
    cells = []
    for rail,wind in product(RAILS,WINDS):
        group = [r for r in rows if r['rail_m']==rail and r['wind_m_s']==wind]
        cell = dict(rail_m=rail,wind_m_s=wind,n=len(group))
        for k in ('app_speed_m_s','proxy_deg','along_error_m','along_pct','height_bias_pct','vector_error_m'):
            v = [r[k] for r in group if r[k] is not None]
            cell[k] = float(np.median(v)) if v else None
        cell.update(max_abs_dv_pct=maximum(group,'exit_dv_pct')['value'],
                    max_abs_dt_pct=maximum(group,'exit_dt_pct')['value'],
                    excess=sum(r['landing_10'] for r in group))
        cells.append(cell)
    table(root/'cells.csv',cells)
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path,default=STUDY)
    parser.add_argument('--resamples',type=int,default=3000)
    print(json.dumps(analyze(**vars(parser.parse_args())),indent=2))

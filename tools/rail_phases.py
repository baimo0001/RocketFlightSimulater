"""Exit-aligned diagnostics for existing simulations. No trajectory generation."""
import argparse
import json
import math
from pathlib import Path

import numpy as np

from tools.rail_analysis import main_rows, read
from tools.rail_comparison import read_trace, ref_events
from tools.rail_study import STUDY, cases, stage_of
from tools.review_features import table

EVENTS = ('rail_exit','burnout','apogee','deployment','landing')
REF = ('LAUNCHROD','BURNOUT','APOGEE','RECOVERY_DEVICE_DEPLOYMENT','GROUND_HIT')
INTERVALS = ('boost','coast','delay','recovery')
PILOTS = ('main_01_04_8','main_03_04_8','main_01_60_2','main_03_60_2')
PAIRS = ('main_04_04_2','main_04_30_2','main_01_04_2','main_01_30_2','main_03_04_2','main_03_30_2')
GRID = np.arange(301)/100.


def downwind(coming_from):
    a=math.radians(coming_from)
    return np.array([-math.sin(a),-math.cos(a)])


def interp(a, t, column):
    if t.min()<a[0,0]-1e-8 or t.max()>a[-1,0]+1e-8:
        raise ValueError('Time not covered by input trace')
    return np.interp(t,a[:,0],a[:,column])


def states(path, engine):
    if engine=='or':
        ev = ref_events(path)
        a = read_trace(path,'states.csv')
        b = read_trace(path,'rail.csv')
        times = np.array([ev[k] for k in REF])
        actual = read_trace(path,'deployment-states.csv')[0]
        # OR may announce the scheduled event before the integration step
        # that actually deploys the device. Retain both times.
        state_t = times.copy()
        state_t[3] = actual[0]
    else:
        ev = json.loads((path/(engine+'-events.json')).read_text())
        a = b = np.load(path/(engine+'.npy'))
        times = state_t = np.array([ev[k] for k in EVENTS])
    if np.any(np.diff(times)<=0) or np.any(np.diff(a[:,0])<0):
        raise ValueError(('Out of order',path,engine))
    t = np.r_[times[0]+GRID,state_t]
    xyz = np.stack([interp(a,t,j) for j in range(1,10)],axis=1)
    if engine=='or':
        xyz[-2] = actual[1:10]
    xyz[:,6:9] /= np.linalg.norm(xyz[:,6:9],axis=1,keepdims=True)
    alpha = np.degrees(interp(b,t,1)) if engine=='or' else interp(a,t,10)
    return dict(axis=xyz[:,6:9],pos=xyz[:,:3],vel=xyz[:,3:6],alpha=alpha,
                tilt=np.degrees(np.arccos(np.clip(xyz[:,8],-1,1))),time=t,events=times,raw=b)


def first_over(diff, limit):
    hits=np.flatnonzero(np.abs(diff)>limit)
    return float(GRID[hits[0]]) if len(hits) else None


def segment(app,ref,axis):
    pa,pb = [d['pos'][-5:,:2]@axis for d in (app,ref)]
    va,vb = [d['vel'][-5:,:2]@axis for d in (app,ref)]
    out = {}
    for i,k in enumerate(EVENTS):
        out.update({k+'_app_m':pa[i],k+'_ref_m':pb[i],k+'_app_v':va[i],k+'_ref_v':vb[i],
                    k+'_cum_m':pa[i]-pb[i],k+'_dv':va[i]-vb[i]})
    for k,value in zip(INTERVALS,np.diff(pa)-np.diff(pb)):
        out[k+'_m']=value
    out['total_m']=pa[-1]-pb[-1]
    out['closed_m']=out['rail_exit_cum_m']+sum(out[k+'_m'] for k in INTERVALS)-out['total_m']
    return out


def compare(row, app, ref):
    axis=downwind(row['from_deg'])
    def trace(data,key):
        return data[key][:len(GRID)]
    curves={}
    for tag,d in [('app',app),('or',ref)]:
        curves[tag+'_tilt_deg']=trace(d,'tilt')
        curves[tag+'_alpha_deg']=trace(d,'alpha')
        curves[tag+'_down_v_m_s']=trace(d,'vel')[:,:2]@axis
        curves[tag+'_down_m']=trace(d,'pos')[:,:2]@axis
        curves[tag+'_horizontal_speed_m_s']=np.linalg.norm(trace(d,'vel')[:,:2],axis=1)
    for key in ('tilt_deg','alpha_deg','down_v_m_s','down_m','horizontal_speed_m_s'):
        curves['delta_'+key]=curves['app_'+key]-curves['or_'+key]
    for key,unit in [('pos','m'),('vel','m_s')]:
        curves['horizontal_'+key+'_gap_'+unit]=np.linalg.norm((trace(app,key)-trace(ref,key))[:,:2],axis=1)
    dot=(trace(app,'axis')*trace(ref,'axis')).sum(axis=1)
    curves['axis_gap_deg']=np.degrees(np.arccos(np.clip(dot,-1,1)))
    out=dict(id=row['id'],solver=row['solver'],rail_m=row['rail_m'],wind_m_s=row['wind_m_s'],
             along_pct=row['along_pct'],first_tilt_s=first_over(curves['delta_tilt_deg'],1.),
             first_axis_s=first_over(curves['axis_gap_deg'],1.),
             max_tilt_gap_deg=np.max(abs(curves['delta_tilt_deg'])),
             max_axis_gap_deg=np.max(curves['axis_gap_deg']),**segment(app,ref,axis))
    out['descent_duration_delta_s'] = np.diff(app['time'][-2:])[0]-np.diff(ref['time'][-2:])[0]
    out['wind_duration_m']=out['descent_duration_delta_s']*row['wind_m_s']
    out['relative_motion_m']=out['recovery_m']-out['wind_duration_m']
    if abs(out['closed_m'])>1e-7 or abs(out['total_m']-row['along_error_m'])>1.e-5:
        raise ValueError(('Not closed',row['id'],out['total_m'],row['along_error_m']))
    if not all(np.isfinite(x).all() for x in curves.values()):
        raise ValueError(('Non-finite trace',row['id']))
    return out,curves


def align(folder, root=STUDY):
    paths={e['id']:folder/stage_of(e)/e['id'] for e in cases('grid')}
    result=[]
    curves=[]
    for row in main_rows(root)+read('cross',root):
        path=paths[row['id']]
        app=states(path,row['solver'])
        ref=states(path,'or')
        out,series=compare(row,app,ref)
        result.append(out)
        if row['id'] in PILOTS+PAIRS:
            for i,time in enumerate(GRID):
                curves.append(dict(id=row['id'],solver=row['solver'],after_exit_s=time,
                                   **{k:v[i] for k,v in series.items()}))
    table(root/'phases.csv',result)
    table(root/'pilot_curves.csv',curves)
    for r in result:
        if r['id'] in PILOTS+PAIRS[:2]:
            print(r['id'],r['solver'],r['first_tilt_s'],r['first_axis_s'],
                  [round(r[k],3) for k in ('boost_m','coast_m','delay_m','recovery_m','total_m','wind_duration_m','relative_motion_m')])


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--folder',type=Path,required=True)
    align(**vars(parser.parse_args()))

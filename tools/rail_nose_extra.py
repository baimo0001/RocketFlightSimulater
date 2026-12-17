"""Diagnose the sign reversal by controlling forebody crossflow and replaying from OR deployment."""
from concurrent.futures import ProcessPoolExecutor
from unittest.mock import patch
from datetime import datetime,timezone
import json
from tools import rail_factorial as original
from tools import rail_replay
from tools.rail_study import STUDY
from tools.rail_nose import variant
from tools.rail_nose_runs import env
from tools.rail_nose_events import verified,archived
from tools.rail_coefficients import csvfile,require,sha,HERE
from tools.rail_complement_summary import read
from tools.rail_manifest import runtime
from tools.rules_dataset import digest

def cross_off(cell,ratio):
    require(cell in ('1010','1011','1110','1111'),cell)
    class NoCross(variant(cell,ratio)):
        def __init__(self,*args):
            super().__init__(*args)
            self.angular.force=self.angular.moment=self.angular.original_strength=0.
    return NoCross

def run_x(job):
    with patch.object(original,'compatibility',cross_off):
        r=original.run(job)
    return dict(r,mode='X0_DFMN_'+job[1],N=int(job[1][-1]),X=0)

def replay(job):
    entry,path,ratio,events=job
    with patch.object(rail_replay,'FlightDynamics',variant('1111',ratio)):
        r=rail_replay.descent(entry,path)
    require(abs(r['or_deploy_s']-float(events['deploy_ref_s']))<1e-8 and
            abs(r['or_drift_m']-float(events['land_ref_m'])+float(events['deploy_ref_m']))<1e-6,'deployment')
    factor=100./float(events['ref_radius_m'])
    dep=float(events['deploy_cum_pp'])
    obs=float(events['land_incr_pp'])
    same=r['delta_m']*factor
    r.update(before_deploy_pp=dep,descent_pp=obs,landing_pp=float(events['land_cum_pp']),
             matched_start_pp=same,matched_duration_pp=r['wind_duration_m']*factor,
             matched_slip_pp=r['relative_motion_m']*factor,entry_state_pp=obs-same,
             own_duration_pp=float(events['land_wind_time_m'])*factor,
             own_slip_pp=float(events['land_air_incr_m'])*factor,
             own_duration_s=float(events['land_app_s'])-float(events['deploy_app_s'])-r['or_descent_s'],
             matched_duration_s=r['app_descent_s']-r['or_descent_s'],tumble=events['tumble'])
    require(abs(dep+obs-r['landing_pp'])<1e-8 and abs(same-r['matched_duration_pp']-r['matched_slip_pp'])<1e-8,
            r['id'],'decomposition')
    return r

def run():
    ex,old,out,cache=env('EX'),env('OLD'),env('NOUT'),env('NR')/'xoff'
    grid=original.load_grid(ex,old)
    events={r['id']:r for r in read(out/'四开关事件逐组.csv')}
    prev={r['id']:r for r in read(STUDY/'descent.csv')}
    plain={r['id']:r for r in read(env('OUT')/'无横流参考阻尼.csv')}
    meta=json.loads((out/'四项全开200组.json').read_text())
    hashes={name:sha(HERE/name) for name in ('rail_nose_extra.py','rail_replay.py','rail_nose.py','rail_factorial.py')}
    stamp=digest([hashes,meta['experiment_hash']])
    info=dict(experiment_hash=stamp,software=runtime(),reference=meta['reference'],input_hashes=hashes,
              common_start=True,cells=['1010','1011','1110','1111'],cached_OR=True)
    jobs=[]
    for key in sorted(grid):
        row,other,path,ratio,refhash=grid[key]
        require(plain[key]['reference_sha']==refhash and sha(path)==other['input_sha256'],key)
        jobs.append((dict(id=key,project=json.loads(path.read_text())),archived(ex,key),ratio,events[key]))
    with ProcessPoolExecutor(5) as pool:
        table=list(pool.map(replay,jobs,chunksize=2))
        check=[abs(r['delta_m']-float(prev[r['id']]['delta_m'])) for r in table if r['id'] in prev]
        require(len(check)==12 and max(check)<1e-6,'historical replay',max(check))
        info.update(reproduced=len(check),matched_drift_check_m=max(check))
        csvfile(out/'同开伞状态回放200组.csv',table)
        print('descent reproduced',len(check),max(check),flush=True)
        for cell in info['cells']:(cache/cell).mkdir(parents=True,exist_ok=True)
        jobs=[(grid[k],cell,cache,stamp) for cell in info['cells'] for k in sorted(grid)]
        rows=[]
        for r in pool.map(run_x,jobs,chunksize=2):
            rows.append(r)
            if len(rows)%200==0:print('X0',len(rows),flush=True)
    error=[abs(r['along_pct']-float(plain[r['id']]['pct'])) for r in rows if r['mode'].endswith('1010')]
    require(len(error)==200 and max(error)<1e-6,'reproduction',max(error))
    path=out/'横流关闭对照800组.csv'
    csvfile(path,rows)
    info.update(max_drift_pp=max(error),landed=len(rows),max_step=max(r['rotation_step_fraction'] for r in rows),
                table_sha256=sha(path),descent_sha=sha(out/'同开伞状态回放200组.csv'),
                done=datetime.now(timezone.utc).isoformat())
    path.with_suffix('.json').write_text(json.dumps(info,ensure_ascii=False,indent=2))

if __name__=='__main__':run()


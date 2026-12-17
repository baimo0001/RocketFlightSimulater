"""Reproduce archived controls from the active working tree or an unpacked source tag."""
import csv
import hashlib
import json
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import sys

sys.path.insert(0,str(Path.cwd()))
from rocket.kernel import integrate_flight
from rocket.motor import build_motor


def one(job):
    root,profile,key,ref=job
    path=root/'archive'/'inputs'/(key+'_app.json')
    project=json.loads(path.read_bytes())
    if profile!='tag':
        project['attitude']['physics']=profile
    f=integrate_flight(project,build_motor(project),retain_samples=False)
    assert f['status']=='landed'
    x,y,h=(float(ref[k]) for k in ('east_m','north_m','apogee_m'))
    dx,dy=f['east_m']-x,f['north_m']-y
    norm=math.hypot(x,y)
    angle=math.radians(project['wind']['direction_deg'])
    along=-dx*math.sin(angle)-dy*math.cos(angle)
    t={e['event']:e['time_s'] for e in f['events']}
    ground=t['landing']
    dep=t['deployment']
    return dict(id=key,profile=profile,input_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                east_m=f['east_m'],north_m=f['north_m'],apogee_m=f['summary']['apogee_m'],
                vector_m=math.hypot(dx,dy),vector_pct=100*math.hypot(dx,dy)/norm if ref['wind'] else None,
                along_pct=100*along/norm if ref['wind'] else None,along_m=along,
                height_pct=100*abs(f['summary']['apogee_m']/h-1),duration_s=ground-dep,
                duration_diff_s=ground-dep-ref['duration_s'],time_diff_s=ground-ref['land_s'],
                ref_tumble=ref['tumble'])


def main():
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument('experiment',type=Path)
    p.add_argument('previous',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--profile',choices=('standard','legacy16','openrocket23','tag'),default='openrocket23')
    p.add_argument('--workers',type=int,default=3)
    a=p.parse_args()
    def read(f):
        with f.open(encoding='utf-8-sig') as src:return list(csv.DictReader(src))
    desc={r['id']:r for r in read(a.previous/'同开伞状态回放200组.csv')}
    jobs=[]
    for r in read(a.previous/'四项全开200组.csv'):
        d=desc[r['id']]
        ref={k:float(r['ref_'+k]) for k in ('east_m','north_m','apogee_m')}
        ref.update(wind=True,duration_s=float(d['or_descent_s']),
                   land_s=float(d['or_descent_s'])+float(d['or_deploy_s']),tumble=int(d['tumble']))
        jobs.append((a.experiment,a.profile,r['id'],ref))
    for folder in sorted((a.experiment/'zero').glob('main_*_0')):
        row=read(folder/'summary.csv')[0]
        event={r['event']:float(r['time_s']) for r in read(folder/'events.csv')}
        row.update(wind=False,duration_s=event['GROUND_HIT']-event['RECOVERY_DEVICE_DEPLOYMENT'],
                   land_s=event['GROUND_HIT'],tumble=int('TUMBLE' in event))
        jobs.append((a.experiment,a.profile,folder.name,row))
    assert len(jobs)==250
    with ProcessPoolExecutor(a.workers) as pool:
        rows=list(pool.map(one,jobs,chunksize=2))
    with a.out.open('w',encoding='utf-8-sig',newline='') as stream:
        w=csv.DictWriter(stream,list(rows[0]))
        w.writeheader()
        w.writerows(rows)


if __name__=='__main__':main()

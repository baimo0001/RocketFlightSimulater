"""Run an interactive edit benchmark alongside a measured B-mode flight workload."""
import argparse
import json
import multiprocessing as mp
import os
from pathlib import Path
import subprocess
import sys
import time


def background(path,start,stop,events,timeout):
    from rocket.kernel import integrate_flight
    from rocket.motor import build_motor
    from rocket.project import load_project
    p=load_project(path)
    p['attitude']['mode']='B'
    p['wind']['speed_m_s']=3.
    motor=build_motor(p)
    events.put('ready')
    if not start.wait(120):
        return
    n=0
    first=time.process_time()
    wall=time.monotonic()
    while not stop.is_set() and time.monotonic()-wall<timeout:
        f=integrate_flight(p,motor,environment={'skip_risk': True},retain_samples=False)
        if f['status']!='landed':
            raise ValueError(f['status'])
        n+=1
    events.put(dict(flights=n,cpu_s=time.process_time()-first,wall_s=time.monotonic()-wall))


def main(project,out,count):
    cpus=os.cpu_count() or 1
    n=max(1,min(6,round(.625*cpus)))
    ctx=mp.get_context('spawn')
    start,stop,events=ctx.Event(),ctx.Event(),ctx.Queue()
    if out.exists():
        raise FileExistsError(out)
    out.parent.mkdir(exist_ok=True,parents=True)
    # A slow measurement is still useful. Report actual latency including every delay.
    timeout=max(100,15*(count+1))
    workers=[]
    try:
        for _ in range(n):
            worker=ctx.Process(target=background,args=(project,start,stop,events,timeout+45))
            worker.start()
            workers.append(worker)
        for _ in workers:
            if events.get(timeout=75)!='ready':
                raise RuntimeError('Background worker failed to initialize')
        start.set()
        subprocess.run([sys.executable,'-m','tools.v2_curve_timing',str(project),str(out),
                        '--count',str(count),'--timeout-s',str(timeout)],check=True,timeout=timeout+30)
        stop.set()
        stats=[events.get(timeout=30) for _ in workers]
    finally:
        stop.set()
        start.set()
        for worker in workers:
            worker.join(timeout=10)
            if worker.is_alive():
                worker.terminate()
                worker.join()
    if any(w.exitcode for w in workers) or not all(x['flights'] for x in stats):
        raise RuntimeError('Incomplete load measurement')
    rec=json.loads(out.read_text(encoding='utf8'))
    rec.update(logical_cpus=cpus,background=stats,
               measured_fraction=sum(x['cpu_s']/x['wall_s'] for x in stats)/cpus)
    out.write_text(json.dumps(rec,indent=2)+'\n',encoding='utf8')
    print(json.dumps({k:rec[k] for k in ('platform','logical_cpus','measured_fraction','cold',
          'p95','missing_preview','stalls','max_gap_s')}),flush=True)


if __name__=='__main__':
    args=argparse.ArgumentParser()
    args.add_argument('output',type=Path)
    args.add_argument('--project',type=Path,default=Path('tests/fixtures/v16/project.json'))
    args.add_argument('--count',default=20,type=int)
    a=args.parse_args()
    main(a.project,a.output,a.count)

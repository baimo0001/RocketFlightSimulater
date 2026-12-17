"""Cancellation latency from a live dispersion, including worker shutdown."""
import argparse
import json
from pathlib import Path
import threading
from time import perf_counter
import numpy as np
from rocket.project import load_project
from rocket.dispersion import run_dispersion


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('file',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    p=load_project(args.file)
    values=[]
    for _ in range(10):
        signal=threading.Event()
        first=[]
        def progress(i,total):
            if i>=4 and not first:
                first.append(perf_counter())
                signal.set()
        r=run_dispersion(p,dict(seed=12345,trials=1000,workers=4,auto_stop=False,
                                attitude_mode='B',wind_speed_mean_m_s=3.),cancel=signal,progress=progress)
        values.append(perf_counter()-first[0])
        assert r['cancelled'] and 4<=r['completed']<1000
    data=dict(times=values,p95_s=float(np.percentile(values,95)),max_s=max(values))
    args.out.write_text(json.dumps(data,indent=2))
    print(data)


if __name__=='__main__':main()

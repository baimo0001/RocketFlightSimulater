"""Portable regression check. Contains no host identifiers, paths or user projects."""
import gzip
import hashlib
import json
import math
import os
import platform
from pathlib import Path
import sys
from . import __version__

REFERENCE_SHA256 = '3e44b3c3083c2ee967a1185ccad8d8a1ec4385f441e2cb39af77b885829e0d74'
LIMIT = .001


def cases():
    data = gzip.decompress((Path(__file__).parent/'assets/platform_v2.json.gz').read_bytes())
    if hashlib.sha256(data).hexdigest() != REFERENCE_SHA256:
        raise ValueError('Platform check fixture digest mismatch')
    return json.loads(data)


def compare(flight, expected):
    order = '/'.join(e['event'] for e in flight['events'])
    if flight['status'] != expected['status'] or order != expected['order']:
        raise ValueError('StatusOrSequence')
    horizontal = 0.
    if expected['status']=='landed':
        horizontal = math.hypot(flight['east_m']-expected['east_m'], flight['north_m']-expected['north_m'])
    elif any(flight[k] is not None for k in ('east_m','north_m')):
        raise ValueError('UnexpectedLanding')
    summary = flight['summary']
    return dict(horizontal_m=horizontal, apogee_m=abs(summary['apogee_m']-expected['apogee_m']),
                duration_s=abs(summary['flight_time_s']-expected['time_s']))


def run():
    import numpy as np
    import scipy
    from .kernel import integrate_flight
    from .motor import build_motor
    from .accelerator import Point
    suite = cases()
    fingerprint = dict(version=__version__,system=platform.system(),release=platform.release(),
        architecture=platform.machine(),logical_cpus=os.cpu_count(),python=platform.python_version(),
        numpy=np.__version__,scipy=scipy.__version__,extension=Point is not None,
        packaged=bool(getattr(sys,'frozen',False)),executable_sha256=hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest())
    failures = []
    maxima = dict(horizontal_m=0., apogee_m=0., duration_s=0.)
    digest = hashlib.sha256()
    landed = 0
    for case in suite['cases']:
        p = case['project']
        i = case['index']
        try:
            flight = integrate_flight(p,build_motor(p),environment={'skip_risk':True},retain_samples=True)
            digest.update(json.dumps(flight,allow_nan=False,sort_keys=True,default=lambda v:v.item()).encode())
            delta = compare(flight,case['expected'])
            landed += flight['status']=='landed'
            for key,value in delta.items():
                maxima[key] = max(maxima[key],value)
            if max(delta.values()) > LIMIT:
                failures.append(dict(index=i, **delta))
        except Exception as err:
            failures.append(dict(index=i,error=type(err).__name__))
    return dict(platform=fingerprint,reference_sha256=REFERENCE_SHA256,seed=suite['seed'],
        profile='standard-gust',count=len(suite['cases']),landed=landed,
        tolerance_m=LIMIT,tolerance_s=LIMIT,max_delta=maxima,failures=failures,
        passed=not failures and len(suite['cases'])==100,output_sha256=digest.hexdigest())


def main(output):
    report = run()
    content = json.dumps(report, indent=2, allow_nan=False)
    if output:
        with output.open('x',encoding='utf8') as stream:
            print(content,file=stream)
    if sys.stdout:
        print(content)
    elif not output:
        import tkinter.messagebox as mb
        mb.showinfo('平台自检',content)
    return 0 if report['passed'] else 1

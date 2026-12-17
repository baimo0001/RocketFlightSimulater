"""Bounded reproduction of synthetic standard B case 444 on a local build.

Emulate only the historical retry decision. Never run an unbounded loop.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import platform
from unittest.mock import patch

import numpy as np
from rocket import kernel
from tools.rules_dataset import write_json
from tools.v2_invariants import check


class DiagnosticStop(Exception):
    pass


def trial(old):
    solve,refine = kernel.solve_ivp,kernel._refine_step
    records = []
    last = {}

    def observe(fun,span,*args,**kwargs):
        result = solve(fun,span,*args,**kwargs)
        dt = np.diff(result.t)
        if dt.size:
            last.clear()
            last.update(start_s=float(span[0]),requested_s=kwargs['max_step'],
                        largest_s=float(dt.max()),step_at_s=float(result.t[np.argmax(dt)]),
                        count=len(dt),grid=sha256(result.t.astype('<f8').tobytes()).hexdigest())
        return result

    def retry(step,limit,retries):
        records.append(dict(last,limit_s=limit,excess_s=last['largest_s']-limit))
        if old:
            if retries>=15:
                raise DiagnosticStop
            return min(step,limit)
        return refine(step,limit,retries)

    with patch.object(kernel,'solve_ivp',observe), patch.object(kernel,'_refine_step',retry):
        try:
            result = check(444,detailed=True,profile='standard-gust')
        except DiagnosticStop:
            result = None
    return dict(stopped=result is None,rejected=records,result=result)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('output',type=Path)
    args=p.parse_args()
    fixed = trial(False)
    legacy = trial(True)
    assert fixed['result']
    if legacy['stopped']:
        tail = legacy['rejected'][-16:]
        assert len(tail)==16 and len({r['grid'] for r in tail})==1
        assert tail[-1]['largest_s']>tail[-1]['requested_s']==tail[-1]['limit_s']
    write_json(args.output,dict(arch=platform.machine(),index=444,
        kernel_sha256=sha256(Path(kernel.__file__).read_bytes()).hexdigest(),
        bounded_old_rule=legacy,current=fixed))

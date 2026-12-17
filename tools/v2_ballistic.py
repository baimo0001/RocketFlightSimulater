"""Check the unassisted compatibility descents against a tighter integration.

The second pass is an offline numerical diagnostic. It does not change the
project, the archived inputs, or the release thresholds.
"""
from hashlib import sha256
from pathlib import Path
import math
import platform
import sys
from unittest.mock import patch

from rocket import kernel
from tools.rules_dataset import write_json
from tools.v2_invariants import check
from tools.v2_parity import read


def compare():
    root=Path(__file__).resolve().parents[1]
    rows=[]
    solve=kernel.solve_ivp
    def tighter(fun,span,state,*args,**kwargs):
        # Selected cases have exactly one unconstrained segment after the apex.
        if span[0]>0 and state[2]>0 and abs(state[5])<1.e-7:
            assert (kwargs['rtol'],kwargs['atol'])==(1.e-10,1.e-12)
            kwargs.update(rtol=1.e-11,atol=1.e-13)
            calls.append((span[0],tuple(state)))
        return solve(fun,span,state,*args,**kwargs)
    for ref in read(root/'validation/v2_release/arm64_1000.csv'):
        if ref['physics']!='openrocket23' or ref['status']!='landed' or 'deployment' in ref['order']:
            continue
        i=int(ref['index'])
        calls=[]
        target=check(i,detailed=True)
        with patch.object(kernel,'solve_ivp',tighter):
            fine=check(i,detailed=True)
        # T_n/20 checks can reintegrate a segment from the same state.
        assert len(set(calls))==1, (i,len(calls))
        assert all(ref[k]==target[k]==fine[k] for k in ('project_hash','order','status')), i
        def distance(other):
            return math.hypot(*(target[k]-float(other[k]) for k in ('east_m','north_m')))
        # The peak includes dense interpolants evaluated at the shared endpoint.
        peak_shift=abs(fine['apogee_m']-target['apogee_m'])
        assert peak_shift<=1.e-9, (i,peak_shift)
        rows.append(dict(index=i,reference_distance_mm=1000*distance(ref),
                         fine_distance_mm=1000*distance(fine),
                         fine_time_ms=1000*abs(target['time_s']-fine['time_s']),
                         peak_delta_m=peak_shift,
                         east_m=target['east_m'],north_m=target['north_m'],
                         output_sha256=target['result_sha256']))
    return dict(architecture=platform.machine(),
                kernel_sha256=sha256(Path(kernel.__file__).read_bytes().replace(b'\r\n',b'\n')).hexdigest(),
                rows=rows)


if __name__=='__main__':
    result=compare()
    print(result['architecture'],len(result['rows']),
          {k:max(r[k] for r in result['rows']) for k in ('reference_distance_mm','fine_distance_mm','fine_time_ms')})
    write_json(Path(sys.argv[1]),result)

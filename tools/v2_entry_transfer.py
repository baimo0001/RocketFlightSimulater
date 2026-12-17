"""Secondary diagnostic. Exchange recorded entry components on a single host."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import math
from pathlib import Path
import platform
from unittest.mock import patch

from rocket import recovery23
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from tools.rules_dataset import digest, write_json
from tools.v2_entry_perturbation import distribution
from tools.v2_invariants import fixture
from tools.v2_validation import write_table


def run(pair):
    native, other = pair
    i = native['index']
    p = fixture(i)
    assert digest(p) == native['project_hash'] == other['project_hash']
    original = recovery23.descent
    rows = []

    def observe(rhs, start, end, state, names, check):
        assert [start]+state[:6].tolist() == native['entry']
        x = other['entry']
        for mask in range(8):
            y = state.copy()
            t = x[0] if mask & 4 else start
            if mask & 2:
                y[:3] = x[1:4]
            if mask & 1:
                y[3:6] = x[4:7]
            ref = original(rhs,t,end,y,names,check)
            if not len(ref.t_events[names.index('landing')]):
                raise ValueError('Missing terminal event')
            tail = ref.y[:2,-1].tolist()+[float(ref.t[-1])]
            if mask == 0:
                unchanged = ref
                assert tail == native['end']
            rows.append(dict(index=i,clock_position_velocity=f'{mask:03b}',steps=ref.nfev,
                vs_native_m=math.dist(tail[:2],native['end'][:2]),
                vs_native_s=abs(tail[2]-native['end'][2]),
                vs_other_m=math.dist(tail[:2],other['end'][:2]),
                vs_other_s=abs(tail[2]-other['end'][2]),exact_end=tail==other['end']))
        return unchanged

    with patch.object(recovery23,'descent',observe):
        integrate_flight(p,build_motor(p),environment={'skip_risk':True},retain_samples=True)
    assert len(rows) == 8
    return rows


def aligned(pair):
    # Preserve the completed deployment phase when the absolute clock moves.
    # The unsynchronized control deliberately keeps the old deployment clock.
    from tools.v2_step_trace import model, run as replay
    native, other = pair
    i = native['index']
    dyn,end = model(native)
    rows = []
    for mask in range(8):
        t,p,v = (other['entry'] if mask & flag else native['entry'] for flag in (4,2,1))
        entry = t[:1]+p[1:4]+v[4:7]
        trace,tail = replay(dyn,end,entry)
        if mask == 0 and tail!=native['end']:
            raise ValueError(('Reconstruction failed',i))
        rows.append(dict(index=i,clock_position_velocity=f'{mask:03b}',steps=len(trace),
            vs_native_m=math.dist(tail[:2],native['end'][:2]),
            vs_native_s=abs(tail[2]-native['end'][2]),
            vs_other_m=math.dist(tail[:2],other['end'][:2]),
            vs_other_s=abs(tail[2]-other['end'][2]),exact_end=tail==other['end']))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ('native','other','output'):
        parser.add_argument(k,type=Path)
    parser.add_argument('--workers',type=int,default=2)
    parser.add_argument('--keep-old-deployment-clock',action='store_true',
                        help='Negative control, may restore a pre-deployment RHS for one call')
    args = parser.parse_args()
    x,y = [json.loads(a.read_text(encoding='utf-8')) for a in (args.native,args.other)]
    assert platform.machine()==x['arch']!=y['arch']
    pairs = list(zip(x['rows'],y['rows'],strict=True))
    assert all(a['index']==b['index'] and bool(a['entry'])==bool(b['entry']) for a,b in pairs)
    pairs = [(a,b) for a,b in pairs if a['entry']]
    assert len(pairs)==90
    rows = []
    with ProcessPoolExecutor(args.workers) as pool:
        for i,chunk in enumerate(pool.map(run if args.keep_old_deployment_clock else aligned,pairs),1):
            rows.extend(chunk)
            if i%10==0:
                print('Exchanged',i,flush=True)
    write_table(args.output.with_suffix('.csv'),rows)
    results = {}
    for mask in range(8):
        group = rows[mask::8]
        results[f'{mask:03b}'] = dict(exact=sum(r['exact_end'] for r in group),
            **{k:distribution([r[k] for r in group])
                for k in ('vs_native_m','vs_native_s','vs_other_m','vs_other_s')})
    write_json(args.output,dict(post_hoc=True,host=x['arch'],other=y['arch'],n=len(pairs),
        fields=['clock','position','velocity'],phase_aligned=not args.keep_old_deployment_clock,results=results))


if __name__=='__main__':
    main()

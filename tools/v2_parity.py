"""Compare the same indexed inputs and results across native build targets."""
import argparse
import csv
import json
import math
from pathlib import Path


def read(path):
    with path.open(encoding='utf-8-sig') as f:return list(csv.DictReader(f))


def compare(reference,trial):
    if len(reference)!=1000 or len(trial)!=1000:
        raise ValueError('The full 1,000-case run is required')
    differences=[]
    maxima={k:0. for k in ('apogee_m','time_s','east_m','north_m')}
    exact=0
    for i,(a,b) in enumerate(zip(reference,trial,strict=True)):
        if int(a['index'])!=i or set(a)!=set(b):
            raise ValueError(('Missing or malformed row',i))
        if a==b:exact+=1
        for k in a:
            if k not in maxima or not a[k] or not b[k]:
                if a[k]!=b[k]:differences.append([i,k])
            else:
                x,y=float(a[k]),float(b[k])
                if not (math.isfinite(x) and math.isfinite(y)):raise ValueError((i,k))
                maxima[k]=max(maxima[k],abs(x-y))
                if not math.isclose(x,y,abs_tol=1.e-6,rel_tol=1.e-8):
                    differences.append([i,k])
    return dict(n=len(reference),exact_rows=exact,max_abs=maxima,
                exact=exact==len(reference),within_tolerance=not differences,violations=differences)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('candidate',type=Path)
    p.add_argument('--reference',type=Path,default=Path('validation/v2_release/arm64_1000.csv'))
    args=p.parse_args()
    data=compare(read(args.reference),read(args.candidate))
    args.candidate.with_suffix('.parity.json').write_text(json.dumps(data,indent=2))
    print(data['exact_rows'],data['max_abs'])
    if not data['within_tolerance']:raise SystemExit(1)

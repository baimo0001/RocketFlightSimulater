"""Select one fixture per block of ten; include the LSODA regression in block 44."""
import csv
import gzip
import hashlib
import json
from pathlib import Path

from tools.v2_invariants import SEED, fixture
from tools.rules_dataset import ROOT, digest


def reference():
    source=ROOT/'validation/v2_diagnostics/followup/standard_arm.csv'
    with source.open(encoding='utf-8-sig') as stream:
        table=list(csv.DictReader(stream))
    cases=[]
    for block in range(100):
        offset=int(hashlib.sha256(f'{SEED}/{block}'.encode()).hexdigest(),16)%10
        i=444 if block==44 else 10*block+offset
        row=table[i]
        p=fixture(i,'standard-gust')
        if int(row['index'])!=i or digest(p)!=row['project_hash']:
            raise ValueError(f'Fixture drift at {i}')
        expected={k:float(row[k]) if row[k] else None for k in ('east_m','north_m','apogee_m','time_s')}
        expected.update(order=row['order'],status=row['status'])
        cases.append(dict(index=i,project=p,expected=expected))
    return json.dumps(dict(seed=SEED,cases=cases),ensure_ascii=False,sort_keys=True,
                      separators=(',',':'),allow_nan=False).encode()


if __name__=='__main__':
    data=reference()
    print(hashlib.sha256(data).hexdigest())
    (ROOT/'rocket/assets/platform_v2.json.gz').write_bytes(gzip.compress(data,mtime=0))

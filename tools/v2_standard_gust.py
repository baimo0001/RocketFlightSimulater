"""Read-only comparison of detailed standard B gust suites. No holdout access."""
import argparse
from collections import Counter
import hashlib
import math
from pathlib import Path

from tools.rules_dataset import digest, write_json
from tools.v2_entry_perturbation import distribution
from tools.v2_invariants import fixture, SEED
from tools.v2_parity import read
from tools.v2_revised_checks import common, revised
from tools.v2_validation import write_table


def analyze(arm, other):
    a,b = read(arm), read(other)
    results = revised(common(a),common(b))
    table = []
    for i,(r,s) in enumerate(zip(a,b,strict=True)):
        p = fixture(i,'standard-gust')
        assert p['wind']['gust_enabled'] and p['attitude']['mode']=='B'
        for trial in (r,s):
            if (trial['project_hash']!=digest(p) or trial['body_hash']!=digest(p['body']) or
                trial['physics']!='standard' or int(trial['index'])!=i or len(trial['result_sha256'])!=64):
                raise ValueError(('Input, ordinal or full result missing',i))
        landed = r['status']==s['status']=='landed'
        def diff(k):
            return abs(float(r[k])-float(s[k]))
        record = dict(index=i,arm_status=r['status'],other_status=s['status'],
            same_status=r['status']==s['status'],same_events=r['order']==s['order'],
            horizontal_m=math.hypot(diff('east_m'),diff('north_m')) if landed else None,
            apogee_m=diff('apogee_m'),time_s=diff('time_s'),
            same_result=r['result_sha256']==s['result_sha256'])
        table.append(record)
    results.update(profile='standard-gust',seed=SEED,arm_counts=dict(Counter(x['status'] for x in a)),
        other_counts=dict(Counter(x['status'] for x in b)),
        same_status=sum(r['same_status'] for r in table),same_events=sum(r['same_events'] for r in table),
        identical_outputs=sum(r['same_result'] for r in table),
        rows_outside=len({k for k,_ in results['violations']}),
        statistics={k:distribution([r[k] for r in table if r[k] is not None])
                    for k in ('horizontal_m','time_s','apogee_m')},
        inputs_sha256=[hashlib.sha256(p.read_bytes()).hexdigest() for p in (arm,other)])
    return results, table


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('arm','other','output'):
        parser.add_argument(key,type=Path)
    args = parser.parse_args()
    result,rows = analyze(args.arm,args.other)
    write_table(args.output.with_suffix('.csv'),rows)
    write_json(args.output,result)
    print(result['rows_outside'],result['maximum'])
    if not result['revised_pass']:
        raise SystemExit(1)

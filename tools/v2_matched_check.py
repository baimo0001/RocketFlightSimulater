"""Secondary check only. No full flights, parameter search or changes to the original gate."""
import argparse
import csv
import gzip
import hashlib
import json
import math
from pathlib import Path

from tools.rules_dataset import digest, verify_fingerprint, write_json
from tools.v2_audit import ARCHIVE, check, read_locked
from tools.v2_recovery_replay import FIELDS, describe, matched_descent
from tools.v2_validation import write_table

LIMIT = .05


def locked():
    protocol, result, rows = read_locked()
    entries = json.loads(gzip.decompress((ARCHIVE/'reference.json.gz').read_bytes()))
    check(len(entries) == 120 and len({e['configuration'] for e in entries}) == 60, 'Pair count')
    return protocol, result, entries, rows


def prepare(archive, dest):
    protocol, result, entries, _ = locked()
    check(json.loads((archive/'reference.json').read_text(encoding='utf8')) == entries, 'Wrong archive')
    states = {}
    for entry in entries:
        folder = archive/'or'/entry['id']
        props = (folder/'input.properties').read_bytes()
        check(hashlib.sha256(props).hexdigest() == entry['runtime']['properties_sha256'], 'Wrong input')
        with (folder/'events.csv').open(encoding='utf-8-sig') as f:
            ev = {row['event']: float(row['time_s']) for row in csv.DictReader(f)}
        for name in ('GROUND_HIT', 'RECOVERY_DEVICE_DEPLOYMENT'):
            check(ev[name] == entry['events'][name], 'Wrong event')
        source = folder/'deployment-states.csv'
        with source.open(encoding='utf-8-sig') as f:
            first = next(csv.DictReader(f))
        state = {k: float(first[k]) for k in ('time_s',) + FIELDS}
        check(all(map(math.isfinite, state.values())) and float(first['on_rail']) == 0, 'Invalid state')
        check(ev['RECOVERY_DEVICE_DEPLOYMENT'] <= state['time_s'] < ev['GROUND_HIT'], 'Wrong clock')
        states[entry['id']] = dict(state=state, log_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
    data = dict(protocol=protocol['sha256'], observations=result['rows_sha256'],
                comparison='post-hoc matched-state check only', threshold_s=LIMIT,
                quantile='linear', metric='p95_abs_s', weighting='all 120 rows, no exclusions',
                time_origin='first recorded deployed state on both clocks', states=states)
    data['sha256'] = digest(data)
    check(not dest.exists(), 'Input snapshot already exists')
    write_json(dest, data)
    print('Locked', len(states), data['sha256'])


def run(source, out):
    protocol, result, entries, rows = locked()
    snapshot = json.loads(source.read_text(encoding='utf8'))
    verify_fingerprint(snapshot)
    check(snapshot['protocol'] == protocol['sha256'] and snapshot['observations'] == result['rows_sha256']
          and snapshot['threshold_s'] == LIMIT, 'Snapshot mismatch')
    check(set(snapshot['states']) == {e['id'] for e in entries}, 'Incomplete states')
    check(not any((out/n).exists() for n in ('matched.csv', 'matched.json')), 'Already evaluated')
    samples = []
    for e, row in zip(entries, rows, strict=True):
        item = matched_descent(e, row, snapshot['states'][e['id']]['state'])
        check(math.isfinite(item['matched_delta_s']) and abs(item['full_delta_s']) == row['descent_abs_s'],
              'Invalid paired outputs')
        samples.append(item)
    summary = dict(post_hoc=True, snapshot=snapshot['sha256'], all=describe(samples),
                   threshold_s=LIMIT, full_gate=None)
    summary['passed'] = summary['all']['matched']['p95'] <= LIMIT
    for k in ('drag_mode', 'tumble', 'early'):
        for v in sorted({s[k] for s in samples}):
            summary[k+'='+str(v)] = describe([s for s in samples if s[k] == v])
    out.mkdir(parents=True, exist_ok=True)
    write_table(out/'matched.csv', samples)
    summary['table_sha256'] = hashlib.sha256((out/'matched.csv').read_bytes()).hexdigest()
    write_json(out/'matched.json', summary)
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--prepare-from', type=Path)
    action.add_argument('--out', type=Path)
    args = parser.parse_args()
    if args.prepare_from:
        prepare(args.prepare_from, args.snapshot)
    else:
        run(args.snapshot, args.out)

"""Read-only check of V2 evidence. Does not simulate, fit, or rescore cases."""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
import hashlib
import json
import math
from pathlib import Path
from statistics import median

from tools.rules_dataset import ROOT, digest, verify_fingerprint, write_json

ARCHIVE = ROOT / 'validation' / 'v2_release'
TEXT = {'id', 'configuration', 'drag_mode', 'nose', 'input_sha256', 'state', 'outside'}


def read(folder, name):
    return json.loads((folder / (name + '.json')).read_text(encoding='utf-8'))


def value(name, text):
    if name in TEXT:
        return text
    if text in ('True', 'False'):
        return text == 'True'
    return json.loads(text) if text else None


def check(test, message):
    if not test:
        raise ValueError(message)


def source_changes(protocol):
    return [name for name,expected in protocol['files'].items()
            if hashlib.sha256((ROOT/name).read_bytes().replace(b'\r\n',b'\n')).hexdigest()!=expected]


def read_locked(folder=ARCHIVE):
    protocol, rules, result = [read(folder, x) for x in ('protocol', 'rules_v4', 'prospective')]
    for item in (protocol, rules, result):
        verify_fingerprint(item)
    check(protocol['rule_sha256'] == rules['sha256'] and
          protocol['sha256'] == result['protocol_sha256'], 'Inconsistent evidence chain')
    check(rules == read(ROOT / 'rocket/assets', 'rules_v4'), 'Bundled rules differ')
    for name, expected in protocol['files'].items():
        # The pre-fix kernel is archived for historical audit only. Release
        # eligibility still checks the live source against the frozen hash.
        path = ROOT / name
        if name == 'rocket/kernel.py' and expected == 'df0ab2ddd59086fddb44a1009eb81eeac628a13b362814ec6554a836c3b89e56':
            path = ARCHIVE.parent/'v2_diagnostics/followup/original/kernel.py.txt'
        data = path.read_bytes()
        check(hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest() == expected, name)
    with (folder / 'prospective.csv').open(encoding='utf-8-sig', newline='') as f:
        rows = [{k: value(k, v) for k, v in r.items()} for r in csv.DictReader(f)]
    check(digest(rows) == result['rows_sha256'], 'Observation fingerprint mismatch')
    entries = json.loads(gzip.decompress((folder / 'reference.json.gz').read_bytes()))
    design = [{k: v for k, v in e.items() if k not in ('events', 'runtime', 'reference')}
              for e in entries]
    check(digest(design) == protocol['design_sha256'], 'Input design mismatch')
    check(len(rows) == len({r['id'] for r in rows}) == protocol['trials'], 'Trial count')
    for r, e in zip(rows, entries, strict=True):
        events = e['events']
        check(r['id'] == e['id'] and digest(e['project']) == r['input_sha256'], 'Input mismatch')
        check(e['runtime']['openrocket'] == '23.09' and all(e['runtime']['checks'].values()),
              'Reference checks failed')
        check(all(r['ref_'+key] == e['reference'][key] for key in ('apogee_m', 'east_m', 'north_m')),
              'Reference position changed')
        check(events['GROUND_HIT'] - events['RECOVERY_DEVICE_DEPLOYMENT'] == r['ref_duration_s'],
              'Reference events changed')
        check(abs(r['t_land'] - r['t_dep'] - r['ref_duration_s']) == r['descent_abs_s'],
              'Duration mismatch')
    return protocol, result, rows


def breakdown(rows, limit):
    pairs = defaultdict(dict)
    failures = []
    for r in rows:
        group = pairs[r['configuration']]
        mode = r['drag_mode']
        check(mode in ('geometry', 'matched') and mode not in group, 'Invalid or duplicate pair')
        duration = r['t_land'] - r['t_dep']
        delta = duration - r['ref_duration_s']
        check(math.isfinite(delta), 'Non-finite duration')
        group[mode] = abs(delta) >= limit
        if group[mode]:
            item = {k: r[k] for k in ('id', 'configuration', 'drag_mode', 'transition', 'nose',
                    'fins', 'rail_m', 'wind_m_s', 'tumble', 'apogee_m', 'ref_apogee_m',
                    'ref_duration_s', 'descent_abs_s', 'vector_pct', 'along_pct')}
            item.update(app_duration_s=duration, delta_s=delta,
                        delta_height_m=r['apogee_m'] - r['ref_apogee_m'])
            failures.append(item)
    check(all(len(g) == 2 for g in pairs.values()), 'Incomplete pairing')
    counts = Counter(('both' if g['matched'] else 'geometry_only') if g['geometry']
                     else ('matched_only' if g['matched'] else 'neither') for g in pairs.values())
    return dict(counts), sorted(failures, key=lambda x: -x['descent_abs_s'])


def warning_checks(stats):
    data = stats['assessment'] or {}
    recall, fpr = data.get('recall'), data.get('false_positive_rate')
    return dict(recall=None if recall is None else recall >= .95,
                false_positive_rate=None if fpr is None else fpr < .10)


def audit(folder=ARCHIVE):
    protocol, result, rows = read_locked(folder)
    limits = protocol['thresholds']
    pairs, failures = breakdown(rows, limits['abs_duration_max_exclusive_s'])
    check(sum(pairs.values()) == protocol['configurations'], 'Configuration count')
    check(len(rows)-len(failures) == result['all']['duration_pass'], 'Duration count')
    checks = result['checks'].copy()
    for label, stats in result['warnings'].items():
        for key, passed in warning_checks(stats).items():
            checks[label+'_'+key] = passed
    stats = read(folder, 'statistics')
    joint = read(folder, 'joint')['rows']
    for key in ('noise', 'parabolic_control'):
        checks[key] = len(stats[key]) == 4 and all(
            r['trials'] == 500 and .93 <= r['hits']/500 <= .97 and abs(r['relative_bias']) <= .2
            for r in stats[key])
    checks['joint'] = len(joint) == 4 and all(
        r['n'] == 500 and r['outside'] == 0 and r['min_sigma_k'] > 0 and .93 <= r['hits']/500 <= .97
        for r in joint)
    split = stats['ellipse']['split']
    checks['ellipse'] = split['repetitions'] == 4096 and .945 <= split['coverage'] <= .955
    flights = [x for x in read(folder, 'flight_cards')['cards'] if x['kind'] == 'ascent'
               and x.get('observed_m') is not None and x.get('predicted_m') is not None]
    n_landing = sum(bool(x['confirmed_landing']) for x in flights)
    checks['flight_count'] = len(flights) >= 8
    checks['landing_count'] = n_landing >= 5
    invariant = read(folder, 'arm64_1000')
    checks['arm64_invariants'] = (invariant['attempted'] == invariant['distinct'] == 1000 and
                                  not invariant['errors'] and sum(invariant['counts'].values()) == 1000)
    bench = folder / 'benchmarks'
    base, fast, chart, ui, cancel = [read(bench, k) for k in
                                    ('v16_baseline', 'fast', 'chart2', 'ui2', 'cancel')]
    check(base['input'] == fast['input'] and all(
          b['completed'] == b['trials'] == 1000 and not b['errors'] for b in (base, fast)),
          'Timing datasets are not comparable')
    checks.update(single=fast['hz'] >= 2*base['hz'] and fast['p95'] <= 1,
                  batch=fast['mc_hz'] >= 2*base['mc_hz'], preview=ui['p95'] <= .1,
                  full_plot=chart['p95_s'] <= .1, stalls=ui['stalls'] == chart['stalls'] == 0,
                  cancel=max(cancel['times']) <= .5)
    return dict(source_changes=source_changes(protocol),protocol=protocol['sha256'], observations=result['rows_sha256'],
                duration_pairs=pairs, duration_violations=len(failures),
                non_tumble_violations=sum(not x['tumble'] for x in failures),
                median_absolute_s=median(r['descent_abs_s'] for r in rows),
                ascents=len(flights), confirmed_in_ascents=n_landing,
                checks=checks, failed=[k for k, v in checks.items() if v is False],
                unassessed=[k for k, v in checks.items() if v is None]), failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, help='Export descriptive tables outside the locked directory')
    parser.add_argument('--require-pass', action='store_true', help='Fail on missing or failed metrics')
    args = parser.parse_args()
    report, failures = audit()
    if args.out:
        check(not args.out.resolve().is_relative_to(ARCHIVE.resolve()), 'Choose a separate directory')
        write_json(args.out/'audit.json', report)
        with (args.out/'duration_violations.csv').open('w', encoding='utf-8-sig', newline='') as f:
            if failures:
                writer = csv.DictWriter(f, fieldnames=list(failures[0]))
                writer.writeheader()
                writer.writerows(failures)
    print(json.dumps(report, indent=2))
    if args.require_pass and (report['source_changes'] or report['failed'] or report['unassessed']):
        raise SystemExit(2)


if __name__ == '__main__':
    main()


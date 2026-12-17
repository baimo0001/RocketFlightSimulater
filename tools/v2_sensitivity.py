"""Numerical sensitivity on development inputs only. No holdout or reference scores."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
import gzip
import json
import math
from pathlib import Path

import numpy as np

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.project import without_source_fields
from tools.rules_dataset import ROOT, digest, write_json
from tools.v2_validation import write_table
from tools.validation_design import load


def selection():
    """Take the first archived configuration per shape/count/transition cell."""
    compressed = (ROOT/'validation/v2_release/extension.json.gz').read_bytes()
    rows = load('development') + json.loads(gzip.decompress(compressed))
    cells = {}
    selected = {}
    for r in rows:
        p = r['project']
        b = p['body']
        key = (b['nose_shape'], b['fin_count'], b['transition_length_m'] > 0)
        if cells.setdefault(key, r['configuration']) != r['configuration']:
            continue
        if not p['wind']['gust_enabled'] or not r['id'].startswith(('development_', 'extension_')):
            raise ValueError(r['id'])
        selected.setdefault((key, r['drag_mode']), (r['id'], p))
    if len(cells) != 12 or len(selected) != 24:
        raise ValueError('Missing development cell')
    return [(identifier, project, mode, model) for identifier, project in selected.values()
            for mode, model in [('A','standard'), ('B','standard'), ('B','openrocket23')]]


def one(job):
    identifier, project, mode, model = job
    p = without_source_fields(deepcopy(project))
    p['attitude'].update(mode=mode, physics=model)
    p['body']['crossflow_enabled'] = False
    def run(settings):
        f = integrate_flight(settings, build_motor(settings), {'skip_risk': True}, retain_samples=False)
        if f['status'] != 'landed':
            raise RuntimeError((identifier, mode, model, f['status']))
        return f
    strict = deepcopy(p)
    strict['solver'].update(method='DOP853', max_step_s=.005, rtol=1e-10, atol=1e-12)
    strict['attitude']['max_step_s'] = .005
    a, b = run(p), run(strict)
    ha, hb = (f['summary']['apogee_m'] for f in (a,b))
    d = math.hypot(a['east_m']-b['east_m'], a['north_m']-b['north_m'])
    h = abs(ha-hb)
    def names(f):
        return '/'.join(e['event'] for e in f['events'])
    return dict(id=identifier, mode=mode, model=model, drag=p['body']['drag_model'],
                seed=p['wind']['seed'], input_sha256=digest(p), tight_sha256=digest(strict),
                events=names(a), tight_events=names(b), same_order=names(a)==names(b),
                delta_apogee_m=h, apogee_pct=100*h/max(1.,abs(hb)),
                delta_horizontal_m=d, vector_pct=100*d/max(1.,math.hypot(b['east_m'],b['north_m'])),
                abs_flight_delta_s=abs(a['summary']['flight_time_s']-b['summary']['flight_time_s']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to((ROOT/'validation/v2_release').resolve()):
        raise ValueError('Choose a separate destination')
    args.output.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(args.workers) as pool:
        rows = list(pool.map(one, selection()))
    write_table(args.output/'sensitivity.csv', rows)
    summary = {}
    for model, mode in [('standard', 'A'), ('standard','B'), ('openrocket23','B')]:
        items = [r for r in rows if r['mode'] == mode and r['model'] == model]
        group = summary[model+'_'+mode] = dict(n=len(items), same_order=sum(r['same_order'] for r in items))
        for k in ('delta_apogee_m','apogee_pct','delta_horizontal_m','vector_pct','abs_flight_delta_s'):
            x = [r[k] for r in items]
            group[k] = dict(median=float(np.median(x)), p95=float(np.percentile(x,95)), maximum=max(x))
    write_json(args.output/'sensitivity.json', summary)
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()


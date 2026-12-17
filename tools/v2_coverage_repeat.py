"""Supplementary, fixed-size replication of the parabolic control. No release rescoring."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.stats import binom

from tools.error_warning_fit import wilson
from tools.rules_dataset import ROOT, write_json
from tools.statistical_review import noise_trials

BATCHES = 20
TRIALS = 500
ROOT_SEED = 20261216
SIGMAS = (.02, .08, .3, 1.)


def run(index):
    seed = int(np.random.SeedSequence([ROOT_SEED, index, 68]).generate_state(1)[0])
    rows = noise_trials(TRIALS, physical=False, seed=seed)
    if tuple(r['sigma_m'] for r in rows) != SIGMAS or any(r['trials'] != TRIALS for r in rows):
        raise ValueError('Unexpected control row')
    return dict(batch=index, seed=seed, rows=rows)


def aggregate(batches):
    if len(batches) != BATCHES or {b['batch'] for b in batches} != set(range(BATCHES)):
        raise ValueError('Incomplete batch list')
    if len({b['seed'] + k for b in batches for k in (0, 1)}) != 2*BATCHES:
        raise ValueError('Repeated stream')
    result = []
    for j, sigma in enumerate(SIGMAS):
        cases = [b['rows'][j] for b in batches]
        hits = sum(c['hits'] for c in cases)
        n = sum(c['trials'] for c in cases)
        result.append(dict(sigma_m=sigma, hits=hits, n=n, coverage=hits/n,
                           wilson95=wilson(hits, n),
                           relative_noise_bias=sum(r['relative_bias'] for r in cases)/BATCHES,
                           min_coverage=min(c['coverage'] for c in cases),
                           max_coverage=max(c['coverage'] for c in cases),
                           batches_inside=sum(.93 <= c['coverage'] <= .97 for c in cases)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to((ROOT/'validation/v2_release').resolve()):
        raise ValueError('Use a separate output directory')
    with ProcessPoolExecutor(args.workers) as pool:
        batches = list(pool.map(run, range(BATCHES)))
    summary = aggregate(batches)
    files = {p: hashlib.sha256((ROOT/p).read_bytes()).hexdigest()
             for p in ('rocket/uncertainty.py', 'tools/statistical_review.py', 'tools/v2_coverage_repeat.py')}
    report = dict(analysis='post-hoc sensitivity only, archived release verdict unchanged',
                  seed=ROOT_SEED, sources=files, trials_per_batch=TRIALS,
                  batches=batches, pooled=summary,
                  probability_at_least_488_if_p95=float(binom.sf(487, 500, .95)))
    write_json(args.output, report)
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()


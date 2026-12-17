"""Pair the exact 12 archived ascent cards with the Git v1.6.0 integrator.

Reuse the notebook/data adapters, without executing any notebook or fitting.
The alias is loaded from the immutable tag, not the legacy UI option.
"""
import argparse
from contextlib import ExitStack
import csv
from dataclasses import replace
from hashlib import sha256
from importlib import import_module, util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch
import zipfile

import numpy as np

from rocket.kernel import integrate_flight
from tools import flight_cards, historical_weather, valkyrie_review
from tools.rules_dataset import DATA, ROOT, digest, write_json, verify_fingerprint
from tools.v2_audit import ARCHIVE, check
from tools.v2_validation import write_table

TAG = '009625d66a823b988c981e90326744b7b95abac1'


def read_tag(directory):
    def git(*args):
        return subprocess.check_output(('git', *args), cwd=ROOT)
    check(git('rev-parse', 'v1.6.0^{commit}').decode().strip() == TAG, 'Tag changed')
    contents = git('archive', '--format=zip', TAG, 'rocket')
    with zipfile.ZipFile(io.BytesIO(contents)) as z:
        z.extractall(directory)
    root = directory/'rocket'
    spec = util.spec_from_file_location('tag16', root/'__init__.py')
    package = util.module_from_spec(spec)
    sys.modules['tag16'] = package
    spec.loader.exec_module(package)
    check(package.__version__ == '1.6.0', 'Wrong version')
    return import_module('tag16.kernel'), import_module('tag16.motor'), import_module('tag16.models')


def stats(rows):
    def summarize(y):
        a = np.abs(y)
        return dict(median=float(np.median(a)), mean=float(np.mean(a)),
                    p95=float(np.percentile(a, 95)), maximum=float(np.max(a)))
    old, new = (np.array([r[k] for r in rows]) for k in ('signed16_pct', 'signed2_pct'))
    delta = abs(new) - abs(old)
    resample = np.random.default_rng(20261217).integers(len(old), size=(20000, len(old)))
    draws = np.median(abs(new[resample]), axis=1)-np.median(abs(old[resample]), axis=1)
    return dict(n=len(rows), tag=summarize(old), standard=summarize(new),
                difference_of_medians_pp=float(np.median(abs(new))-np.median(abs(old))),
                paired_median_change_pp=float(np.median(delta)),
                bootstrap_difference_of_medians_95_pp=np.percentile(draws,[2.5,97.5]).tolist(),
                smaller=int((delta<0).sum()), larger=int((delta>0).sum()),
                largest_absolute_change_pp=float(max(abs(delta))))


def compare(source, tag):
    frozen = json.loads((ARCHIVE/'flight_cards.json').read_text(encoding='utf8'))
    verify_fingerprint(frozen)
    cards = {r['name']: r for r in frozen['cards'] if r['kind']=='ascent'}
    check(len(cards)==12, 'Wrong ascent count')
    old_kernel, old_motor, old_models = tag
    rows = []
    calls = []

    def both(p, motor, *, models, retain_samples, ascent_only):
        check(ascent_only and p['attitude']['mode']=='B' and
              p['attitude']['physics']=='standard' and not p['body']['crossflow_enabled'],
              'Expected the archived standard B profile')
        before = digest(p)
        motor16 = old_motor.build_motor(p)
        for name in ('time','thrust','remaining'):
            check(np.array_equal(getattr(motor16,name),getattr(motor,name)), 'Different motor data')
        # The shared adapter supplies published inertia, the measured/tabled
        # drag and the archived weather profile to both sets of equations.
        old = replace(old_models.build_models(p), mass=models.mass, atmosphere=models.atmosphere,
                      aerodynamics=models.aerodynamics)
        a = old_kernel.integrate_flight(p,motor16,models=old,retain_samples=False,ascent_only=True)
        b = integrate_flight(p,motor,models=models,retain_samples=False,ascent_only=True)
        check(before == digest(p) and a['status']==b['status']=='apogee', 'Unpaired input or endpoint')
        calls.append((a['summary']['apogee_m'], b['summary']['apogee_m'], before))
        return b

    with (DATA/'rocketpy_examples.csv').open(encoding='utf8') as handle, ExitStack() as stack:
        for module in (flight_cards, historical_weather, valkyrie_review):
            stack.enter_context(patch.object(module, 'integrate_flight', both))
        for spec in csv.DictReader(handle):
            name = spec['example']
            if name not in cards:
                continue
            calls.clear()
            expected = cards[name]
            current = flight_cards.archive_card(source, spec)
            for key in ('source_hashes','notebook_sha1','weather_sha256','surface_control_sha256',
                        'observed_m','weather_utc','weather','kind'):
                check(current.get(key)==expected.get(key), f'{name} changed {key}')
            # The existing adapter explicitly selects the archived UTC profile
            # among its weather controls. Never select by distance to observation.
            index = {'Prometheus': 1, 'Valkyrie': 5}.get(name, 0)
            a, b, fingerprint = calls[index]
            obs = expected['observed_m']
            check(current['predicted_m']==b and abs(expected['predicted_m']-b)<1.e-6, f'{name} control')
            x,y = 100.*(a/obs-1.),100.*(b/obs-1.)
            rows.append(dict(name=name, observed_m=obs, tag16_m=a, standard2_m=b,
                             signed16_pct=x,signed2_pct=y,abs_change_pp=abs(y)-abs(x),
                             height_change_m=b-a, project_sha256=fingerprint, card_sha256=digest(expected)))
            print(name, round(x,6), round(y,6),flush=True)
    check(len(rows)==len(cards) and {r['name'] for r in rows}==set(cards),'Missing cards')
    return rows, dict(tag_commit=TAG, cards_sha256=frozen['sha256'], profile='standard B',
                      source_commit=frozen['commit'], adapter='same weather, mass and drag providers',
                      legacy_kernel_sha256=sha256(Path(old_kernel.__file__).read_bytes()).hexdigest(),
                      bootstrap='20,000 paired card resamples, seed 20261217, percentile',
                      **stats(rows))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        rows, report = compare(args.source, read_tag(Path(folder)))
    args.out.mkdir(exist_ok=True,parents=True)
    write_table(args.out/'paired_flights.csv', rows)
    write_json(args.out/'paired_flights.json', report)
    print(json.dumps(report,indent=2))

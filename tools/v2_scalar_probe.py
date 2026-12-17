"""Float-only control for 90 archived gust descents, without editing the solver."""
import argparse
import csv
import json
import math
import platform
from pathlib import Path
from unittest.mock import patch

from rocket.atmosphere import StandardAtmosphere
from rocket.wind import ProfileWind
from tools.v2_invariants import check

ROOT = Path(__file__).resolve().parents[1]


def capture(output):
    velocity, air, gravity = ProfileWind.velocity, StandardAtmosphere.at, StandardAtmosphere.gravity
    counts = dict(time=0, z=0, air=0, gravity=0)

    def wind(self, t, pos):
        counts['time'] += type(t) is not float
        counts['z'] += type(pos[2]) is not float
        return tuple(map(float, velocity(self, float(t), tuple(map(float, pos)))))

    def at(self, h):
        counts['air'] += type(h) is not float
        return air(self, float(h))

    def g(self, h):
        counts['gravity'] += type(h) is not float
        return float(gravity(self, float(h)))

    with (ROOT/'validation/v2_diagnostics/followup/step_trace.csv').open(encoding='utf-8-sig') as f:
        indices = [int(row['index']) for row in csv.DictReader(f)]
    if len(set(indices)) != 90:
        raise ValueError('Wrong cohort')
    with (patch.object(ProfileWind, 'velocity', wind),
          patch.object(StandardAtmosphere, 'at', at),
          patch.object(StandardAtmosphere, 'gravity', g)):
        rows = [check(i, detailed=True) for i in indices]
    output.write_text(json.dumps(dict(machine=platform.machine(), non_native=counts, rows=rows),
                                 indent=2)+'\n', encoding='utf8')


def compare(arm, intel):
    distances = []
    for path, ref in [(arm, 'first'), (intel, 'rosetta1')]:
        with (ROOT/f'validation/v2_diagnostics/parity/{ref}.csv').open(encoding='utf-8-sig') as f:
            original = {int(x['index']):x for x in csv.DictReader(f)}
        sample = json.loads(path.read_text())
        positions = {}
        changed = 0
        for row in sample['rows']:
            old = original[row['index']]
            assert all(old[k]==row[k] for k in ('order','status','project_hash')) and row['status']=='landed'
            pos = (row['east_m'], row['north_m'])
            changed += pos != (float(old['east_m']),float(old['north_m']))
            positions[row['index']] = pos
        print(sample['machine'], sample['non_native'], 'positions changed within host', changed)
        distances.append(positions)
    a,b=distances
    assert a.keys()==b.keys() and len(a)==90
    delta = [math.dist(a[i],b[i]) for i in a]
    print('Above 1 mm',sum(d>.001 for d in delta),'maximum (m)',max(delta))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('paths',nargs='+',type=Path)
    paths=p.parse_args().paths
    if len(paths)==1:
        capture(*paths)
    else:
        compare(*paths)

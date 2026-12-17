"""Replay RocketPy's Valetudo summary separately from the two flight logs.

Source: the Valetudo 2019 example at the same RocketPy revision as the logs.
Only a reported apogee and drift survive. No measured wind, time series or
surveyed landing is available. Never fit to the reported outcomes.
"""
import argparse
from dataclasses import replace
from hashlib import sha256
import math
from pathlib import Path
from types import MethodType

import numpy as np

from rocket.aerodynamics import DragEstimate
from rocket.error_warnings import load_rules
from rocket.kernel import integrate_flight
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.project import default_project, validate_project
from tools.public_flight_validation import PIN, PublishedMass, tangent_model
from tools.rules_dataset import DATA, FEATURES, digest, labels, write_json

SOURCE = DATA / 'valetudo'
UPSTREAM = f'https://github.com/RocketPy-Team/RocketPy/blob/{PIN}/'
TABLES = {
    'data/rockets/valetudo/Cd_PowerOff_RASAero.csv':
        'e21edefacdb497112eebbca562220b049f07c297c6bba87635f2dca04a1b84a0',
    'data/rockets/valetudo/Cd_PowerOn_RASAero.csv':
        '8e24d7d382f6de81360a6ac7bf58acaca0a4fafefb210de5813923aa9a53aed5',
    'data/motors/projeto-jupiter/keron_thrust_curve.csv':
        'af2a05db59cf1b03c6322f863aec0d7ded04e5222ee89d0da1200b3b559fc776',
}


def load_tables():
    tables = {}
    for relative, expected in TABLES.items():
        path = SOURCE / Path(relative).name
        if sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f'Unexpected RocketPy source: {path.name}')
        tables[path.name] = np.loadtxt(path, delimiter=',')
    return tables


def simulate(tables, enabled, archived=False, wind=None, lag=1.):
    project = default_project()
    project['name'] = 'Valetudo 2019 (retrospective summary only)'
    project['attitude']['mode'] = 'B'
    project['solver'].update(max_time_s=600., rtol=1e-8, atol=1e-10)
    # Notebook axis points forward. The tip is 1.134 m forward of the origin.
    tip = 1.134
    length = tip + 1.024
    project['body'].update(
        crossflow_enabled=enabled, length_m=length, diameter_m=.0809, nose_length_m=.274,
        fin_count=3, fin_span_m=.077, fin_root_m=.058, fin_tip_m=.018,
        fin_sweep_m=.058-.018, fin_position_m=tip+.906, drag_model='constant',
        parts=[dict(name='Published airframe', mass_kg=8.257, position_m=tip,
                    length_m=0., radius_m=.04045)])
    # Input validation requires zero endpoints. Preserve every published value
    # and interval, adding 1 microsecond of padding on each side. No rescaling.
    raw = tables['keron_thrust_curve.csv']
    pad = 1e-6
    curve = [[0., 0.], *[[float(t+pad), float(y)] for t,y in raw],
             [float(raw[-1,0]+2*pad), 0.]]
    project['motor'].update(
        mode='curve', curve=curve,
        dry_mass_kg=.001, position_m=length-.42, propellant_position_m=length-.42,
        propellant_mass_kg=6*math.pi*(.0214**2-.00965**2)*.120*1707,
        length_m=6*.120+5*.006, diameter_m=.0428, nozzle_position_m=length)
    # Follow the notebook's active environment, not the unused wind parameter.
    project['launch'].update(altitude_m=668., rail_length_m=5.7-(.224+1.024),
                             rail_tilt_deg=90.-84.7, rail_azimuth_deg=53.)
    project['wind'].update(mode='constant', speed_m_s=0., gust_enabled=False)
    if wind is not None:project['wind'].update(wind)
    project['recovery'].update(mode='apogee', delay_s=lag, inflation_time_s=0.,
                               area_m2=.349*1.3, drag_coefficient=1.)
    validate_project(project)
    motor = build_motor(project)
    raw_integral = float(np.diff(raw[:,0]) @ ((raw[1:,1]+raw[:-1,1])/2))
    if abs(motor.total_impulse_ns/raw_integral-1.) >= 1e-8:
        raise ValueError('Endpoint padding altered the archived integral')
    mass = PublishedMass(project, motor, 8.257, tip, 3.675)
    aero = tangent_model(project, enabled)

    def coefficients(self, mach, reynolds, powered=False):
        table = tables['Cd_PowerOn_RASAero.csv' if powered else 'Cd_PowerOff_RASAero.csv']
        cd = float(np.interp(mach, table[:, 0], table[:, 1]))
        return DragEstimate(cd, 0., 0., 0., 0., reynolds)

    # Override this fixture's axial drag only. No production class is patched.
    base = aero.base if enabled else aero
    base.coefficients = MethodType(coefficients, base)
    if archived:
        # Preserve the published v2 replay with its linear normal law.
        class ArchivedProvider:
            def __init__(self,base):self.provider=base
            def __getattr__(self,name):return getattr(self.provider,name)
        aero=ArchivedProvider(aero)
    models = replace(build_models(project), mass=mass, aerodynamics=aero)
    flight = integrate_flight(project, motor,models=models,environment={'archived_v2':archived},retain_samples=False)
    if flight['status'] != 'landed':
        raise ValueError(f"Valetudo replay incomplete: {flight['status']}")
    summary = flight['summary']
    features = {**summary, 'wind_m_s': project['wind']['speed_m_s'], 'rail_length_m': project['launch']['rail_length_m']}
    return dict(model='crossflow' if enabled else 'legacy', apogee_m=summary['apogee_m'],
                distance_m=math.hypot(flight['east_m'], flight['north_m']),
                features={k: features[k] for k in FEATURES},
                scope_flags=flight['assessment']['scope_flags'],
                error_flags=flight['assessment']['error_flags'])


def replay():
    tables = load_tables()
    rows = [simulate(tables, enabled,archived=True) for enabled in (False, True)]
    # Kept separate from model inputs. Rounded recovery summary, not a track.
    reference = dict(apogee_m=860., distance_m=350.9, east_west_m=350., north_south_m=25.)
    for row in rows:
        row.update(labels(row['apogee_m'], row['distance_m'], reference))
    result = dict(
        kind='supplementary retrospective comparison to published summary only',
        reference=reference, rules_sha256=load_rules()['sha256'],
        notebook=UPSTREAM+'docs/examples/valetudo_flight_sim.ipynb',
        source_sha256={UPSTREAM+k: v for k,v in TABLES.items()},
        license='../public_sources/LICENSE_RocketPy',
        limitations=['Original flight recordings lost, reported values rounded.',
                     'Still air as in the executed notebook, no measured wind history.',
                     'Zero endpoints padded by 1 microsecond per side, relative integral change below 1e-8.',
                     'Deterministic recovery delay, no sensor noise or sampling latency.',
                     'Not pooled with recorded flight logs or prospective OpenRocket cases.'],
        rows=rows)
    result['sha256'] = digest(result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=DATA.parent/'reproduced-valetudo.json')
    args = parser.parse_args()
    report = replay()
    write_json(args.output, report)
    for item in report['rows']:
        print(item['model'], item['apogee_m'], item['distance_m'], item['error_flags'])

"""Exploratory matched comparisons, separate from the frozen prospective scores."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import csv
import hashlib
from itertools import product
import json
import math
import os
from pathlib import Path
import subprocess
import numpy as np

from rocket.project import validate_project
from tools.rules_dataset import DATA, digest
from tools.rail_manifest import log_input
from tools.validation_design import DEST, load, properties, read_reference, vector_labels

RAILS = (.4, 1., 1.5, 3., 6.)
WINDS = (0., 2., 4., 6., 8.)
SOURCES = ('01_1','04_1','13_3','41_3','44_5','03_1','40_3','45_3','37_5','54_5')
GUST_CONFIGS = (1,13,44,3,40)
SAMPLES = ('repeat','grid','gust')
STUDY = DEST.parent / 'rail_study'


def indexed(path):
    with path.open(encoding='utf-8') as stream:
        return {r['id']: r for r in csv.DictReader(stream)}


def stream_seed(nr,replicate,purpose):
    # Java takes one signed int. Derive independent child streams for all consumers.
    return int(np.random.SeedSequence([nr,replicate,purpose]).generate_state(1)[0]) & 0x7fffffff


def stage_of(e):
    p = e['project']
    if e['kind']!='main':
        return e['kind'] if e['kind'] in ('repeat','gust') else 'slices'
    cell = (p['launch']['rail_length_m'],p['wind']['speed_m_s'])
    if not cell[1]:
        return 'zero'
    if e['configuration'][-2:] in ('01','03') and cell in ((.4,8.),(6.,2.)):
        return 'corners'
    return 'main'


def cases(sample):
    """Overrides apply to new cases only. The repeat uses the archived input verbatim."""
    observations = indexed(DEST/'holdout.csv')
    archived = {e['id']:e for e in load('holdout')}
    result = []
    for i, suffix in enumerate(SOURCES):
        entry = archived['holdout_'+suffix]
        key = entry['id']
        nr = int(suffix[:2])
        h = observations[key]
        excess = h['landing_10']=='True'
        if (h['drag_mode']!='matched' or excess!=(i<5) or h['apogee_5']!='False' or
                h['input_sha256']!=digest({k:v for k,v in entry.items() if k!='reference'})):
            raise ValueError(('Unexpected source data',key))
        if sample == 'repeat':
            result.append(dict(entry,source=key,kind='repeat',excess=excess))
            continue

        def add(kind, length, speed, tilt='', replicate=0):
            seed = stream_seed(nr,replicate,1)
            name = f'{kind}_{nr:02d}_{int(length*10):02d}_{int(speed)}'
            if tilt:
                name += '_'+tilt
            if kind=='gust':
                name += f'_{replicate}'
            p = deepcopy(entry['project'])
            p['name'] = name
            p['attitude']['mode'] = 'B'
            p['body'].update(crossflow_enabled=False,drag_model='geometry' if kind=='geometry' else 'constant')
            w = p['wind']
            w.update(mode='constant',speed_m_s=speed,seed=seed,gust_enabled=kind=='gust',shear_exponent=0.)
            p['launch'].update(rail_length_m=length,rail_tilt_deg=5. if tilt else 0.)
            if tilt:
                p['launch']['rail_azimuth_deg'] = (w['direction_deg']+(180 if tilt=='down' else 0))%360
            validate_project(p)
            result.append(dict(id=name,source=key,configuration=entry['configuration'],kind=kind,
                               drag_mode='geometry' if kind=='geometry' else 'matched',
                               seed=seed,replicate=replicate,number=nr,project=p,excess=excess))

        if sample == 'grid':
            for length,speed in product(RAILS,WINDS):
                add('main',length,speed)
            for length,speed in product((.4,1.5),(4.,8.)):
                add('geometry',length,speed)
            for tilt in ('up','down'):
                add('tilt',1.5,6.,tilt)
        elif sample == 'gust':
            if nr in GUST_CONFIGS:
                for length,speed,j in product((.4,3.),(4.,8.),range(5)):
                    add('gust',length,speed,replicate=j)
        else:
            raise ValueError(sample)
    return result


def verified_gust():
    settings=json.loads((STUDY/'g0.json').read_text())
    if not all(settings[k]['passed'] for k in ('validation','first_60s')):
        raise ValueError('G0 wind agreement is incomplete. No gust flights.')
    return settings


def study_properties(e):
    from tools.validate_configuration_matrix import reference_properties
    from rocket.wind import reference_wind
    if e['kind']=='repeat':
        content = properties(e)
    else:
        p = e['project']
        w = p['wind']
        content = reference_properties(p,e['drag_mode']=='matched',0.)
        args = dict(rail_angle_deg=p['launch']['rail_tilt_deg'],
                    rail_direction_deg=p['launch']['rail_azimuth_deg'],
                    summary_only='true',simulation_seed=stream_seed(e['number'],e['replicate'],3))
        if e['kind']=='gust':
            args.update(pink_seed=stream_seed(e['number'],e['replicate'],2),pink_mean=w['speed_m_s'],pink_from_deg=w['direction_deg'],
                        pink_sigma=w['speed_m_s']*w['gust_fraction']*verified_gust()['scale'])
        else:
            # ENU air velocity in the app, coming-from vector in OR 23.09.
            east,north = reference_wind(w)
            args.update(east_wind=f'{-east},{-east}',north_wind=f'{-north},{-north}')
        content += ''.join(f'{k}={v}\n' for k,v in args.items())
    return content+'rail_trace_end_s=4.0\n'


def differences(height, east, north, ref, direction):
    d = vector_labels(height, east, north, ref, direction)
    a = math.radians(direction)
    down = -(ref['east_m']*math.sin(a) + ref['north_m']*math.cos(a))
    return dict(d, ref_down_m=down, bias_pct=100*d['along_error_m']/down if down>5. else None,
                height_bias_pct=100*(height/ref['apogee_m']-1),
                vector_pct=100*d['vector_error_m']/max(5., d['reference_radius_m']))


def export(entries, folder, jar, classes, workers):
    checksum = hashlib.sha256(jar.read_bytes()).hexdigest()
    if checksum != json.loads((DATA/'training_inputs.json').read_text())['jar_sha256']:
        raise ValueError('Unexpected JAR')
    folder.mkdir(exist_ok=True, parents=True)
    def batch(start):
        lines = []
        group = entries[start:start+12]
        for e in group:
            path = folder / e['id']
            path.mkdir(exist_ok=True)
            props = path / 'input.properties'
            props.write_text(study_properties(e))
            log_input(path,'or',jar=jar)
            lines.append(f'{props}\t{path}')
        index = folder / f'{start}.txt'
        index.write_text('\n'.join(lines))
        args = ['java','-Xmx512m','-Djava.awt.headless=true','-Dfile.encoding=UTF-8',
                '-Djava.util.prefs.userRoot='+str(folder / f'prefs-{start}'),
                '--add-opens=java.base/java.lang=ALL-UNNAMED',
                '-cp',os.pathsep.join(map(str,(classes,jar))),'OpenRocketReference','--batch',str(index)]
        with (folder / f'{start}.log').open('w') as log:
            subprocess.run(args, stdout=subprocess.DEVNULL, stderr=log, check=True, timeout=600)
        for e in group:
            ref = read_reference(e,folder/e['id'])['reference']
            # Recovery can vary between JVM runs. Original comparisons always
            # use the archived landing. Require ascent and exit to agree here.
            if 'reference' in e and any(abs(ref[k]-e['reference'][k])>1e-7 for k in
                    ('launch_rod_speed_m_s','max_ascent_speed_m_s','apogee_m','max_mach','effective_rail_m')):
                raise ValueError(('Reference changed',e['id'],ref,e['reference']))
            speed = ref['launch_rod_speed_m_s']
            if not speed>0:
                raise ValueError(('Missing guide event',e['id']))
        print('verified',start,len(group),flush=True)
    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(batch,range(0,len(entries),12)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('sample',choices=['repeat','zero','corners','main','slices','gust'])
    for k in ('folder','jar','classes'):
        parser.add_argument('--'+k, type=Path, required=True)
    parser.add_argument('--workers',type=int, default=3)
    args = parser.parse_args()
    entries = [e for e in cases(args.sample if args.sample in SAMPLES else 'grid') if stage_of(e)==args.sample]
    export(entries,args.folder.resolve()/args.sample,args.jar,args.classes,args.workers)

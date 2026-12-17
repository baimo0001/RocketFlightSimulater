"""Frozen group-level design and paired external references with identical ENU wind."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
import csv
import hashlib
from itertools import product
import json
import math
import os
from pathlib import Path
import subprocess

import numpy as np
from scipy.stats import qmc

from rocket.models import build_models
from rocket.project import validate_project
from tools.rules_dataset import ROOT, DATA, digest, write_json, verify_fingerprint

DEST=ROOT/'validation/rules_v3'
SEEDS={'development':2026121301,'holdout':2026122302}
LEVELS=list(product((.4,1.5,3.),('matched','geometry')))


def vector_labels(height,east,north,ref,direction):
    de=east-ref['east_m']
    dn=north-ref['north_m']
    angle=math.radians(direction)
    distance=math.hypot(de,dn)
    radius=math.hypot(ref['east_m'],ref['north_m'])
    da=abs(height-ref['apogee_m'])
    if ref['apogee_m']<=0:raise ValueError('Missing reference apogee')
    metrics=dict(along_error_m=-de*math.sin(angle)-dn*math.cos(angle),
                 cross_error_m=de*math.cos(angle)-dn*math.sin(angle),vector_error_m=distance,
                 reference_radius_m=radius,apogee_error_fraction=da/ref['apogee_m'])
    for target in (5,10,20):
        metrics['apogee_'+str(target)]=da>ref['apogee_m']*target/100.
        metrics['landing_'+str(target)]=distance>max(5.,radius*target/100.)
    return metrics


def design(name):
    archive=DEST/(name+'_inputs.json.gz')
    if archive.exists():
        import gzip
        return json.loads(gzip.decompress(archive.read_bytes()))
    return recreate(name)


def recreate(name, *, seed=None):
    from tools.validate_3d import wind_project
    from tools.validate_configuration_matrix import set_margin
    seed=SEEDS[name] if seed is None else seed
    rng=np.random.default_rng(seed)
    geometry=qmc.Sobol(10,scramble=True,seed=seed).random_base2(6)[:60]
    conditions=qmc.Sobol(5,scramble=True,seed=seed+100).random_base2(9)[:360]
    # Independent permutations prevent parity and direction coupling to the factorial.
    conditions=conditions[rng.permutation(360)]
    levels=list(product(('conical','ellipsoid','parabolic'),(3,4)))*10
    rng.shuffle(levels)
    choice=rng.permutation(np.tile(np.arange(6),10))
    rows=[]
    for i,(shape,count) in enumerate(levels):
        x=list(map(float,geometry[i]))
        base=wind_project(2.,0.)
        # V3 archives predate the explicit profile selector.
        if name in SEEDS:base['attitude'].pop('physics',None)
        # Freeze the historical advisory metadata as well as physical inputs.
        # This presentation-only field was changed after data collection.
        for rule in base['site_rules']['rules']:
            if rule['id']=='small_angle_scope':
                rule.update(metric='max_alpha_deg',threshold=10.,message='超过小攻角近似范围，需独立复核')
        b=base['body']
        b.update(nose_shape=shape,fin_count=count,diameter_m=.04+.024*x[0],nose_length_m=.12+.12*x[1],
                 fin_root_m=.11+.06*x[2],fin_tip_m=.035+.05*x[3],fin_span_m=.05+.04*x[4],
                 fin_sweep_m=.02+.06*x[5])
        b['fin_position_m']=b['length_m']-b['fin_root_m']-.03
        for part in b['parts']:part['mass_kg']*=.85+.55*x[6]
        set_margin(base,1.05+1.2*x[7])
        base['recovery'].update(area_m2=.08+.08*x[8],delay_s=.25+.55*x[9])
        base['attitude']['mode']='B'
        base['solver'].update(rtol=1.e-7,atol=1.e-9,max_time_s=180.)
        group=f'{name}_{i+1:02d}'
        for j,(rail,drag_mode) in enumerate(LEVELS):
            if name=='holdout' and j!=choice[i]:continue
            p=copy.deepcopy(base)
            identifier=group+f'_{j+1}'
            p['name']=identifier
            p['body']['drag_model']='geometry' if drag_mode=='geometry' else 'constant'
            p['launch'].update(rail_length_m=rail)
            k=i*6+j
            v,az,tilt,head,gust=map(float,conditions[k])
            p['wind'].update(mode='constant',speed_m_s=1.+11*v,direction_deg=360.*az,gust_enabled=True,
                             gust_step_s=.25,gust_fraction=.02+.13*gust,seed=seed+k)
            p['launch'].update(rail_tilt_deg=tilt*6.,rail_azimuth_deg=360.*head)
            validate_project(p)
            rows.append(dict(id=identifier,configuration=group,drag_mode=drag_mode,geometry=digest(b),
                             seed=p['wind']['seed'],project=p))
    return rows


def properties(entry):
    from tools.validate_configuration_matrix import reference_properties
    p=entry['project']
    wind=build_models(p).wind
    series=np.array([wind.velocity(i*wind.step,(0.,0.,0.))[:2] for i in range(len(wind.gusts))])
    extras={'rail_angle_deg':p['launch']['rail_tilt_deg'],'rail_direction_deg':p['launch']['rail_azimuth_deg'],
            'summary_only':'true','wind_step':wind.step,
            'east_wind':','.join(map(str,-series[:,0])),'north_wind':','.join(map(str,-series[:,1]))}
    return reference_properties(p,entry['drag_mode']=='matched',0.)+'\n'.join(f'{k}={v}' for k,v in extras.items())+'\n'


def read_reference(entry,path):
    from rocket.mass import MassModel
    from rocket.motor import build_motor
    p=entry['project']
    with (path/'summary.csv').open() as stream:
        ref={k:float(v) for k,v in next(csv.DictReader(stream)).items()}
    motor=build_motor(p)
    m=MassModel(p,motor).at(ref['initial_time_s'])
    tilt,az=[math.radians(p['launch'][key]) for key in ('rail_tilt_deg','rail_azimuth_deg')]
    expected=np.array([math.sin(tilt)*math.sin(az),math.sin(tilt)*math.cos(az),math.cos(tilt)])
    axis=np.fromstring((path/'axis.csv').read_text(),sep=',')
    checks=dict(axis=bool(np.allclose(expected,axis,rtol=0.,atol=1e-7)),mass=abs(m.mass_kg-ref['initial_mass_kg'])<1e-7,
                inertia=abs(m.inertia_kg_m2/ref['initial_inertia_kg_m2']-1)<1e-6,
                cg=abs(m.cg_m-ref['initial_cg_m'])<1e-7,
                rail=abs(ref['effective_rail_m']-p['launch']['rail_length_m'])<1e-9,
                impulse=abs(motor.total_impulse_ns/ref['total_impulse_ns']-1)<1e-6)
    if not all(checks.values()) or not all(map(math.isfinite,ref.values())):
        raise ValueError((entry['id'],checks,expected,axis,ref))
    return dict(id=entry['id'],input_sha256=digest(entry),checks=checks,reference=ref)


def generate(name,folder,jar,classes,workers,smoke=False):
    frozen=None
    if name=='holdout':
        rules=json.loads((DEST/'frozen.json').read_text())
        verify_fingerprint(rules)
        frozen=rules['sha256']
    sha=hashlib.sha256(jar.read_bytes()).hexdigest()
    if sha!=json.loads((DATA/'training_inputs.json').read_text())['jar_sha256']:raise ValueError('Wrong JAR')
    dest=DEST/(name+'_reference.json')
    if not smoke and dest.exists():raise FileExistsError('Frozen reference already exists')
    entries=design(name)
    if smoke:entries=entries[:2]
    folder.mkdir(exist_ok=True,parents=True)
    def batch(start):
        todo=entries[start:start+12]
        files=[]
        for entry in todo:
            path=folder/entry['id']
            path.mkdir(exist_ok=True)
            props=path/'input.properties'
            props.write_text(properties(entry))
            files.append(f'{props}\t{path}')
        index=folder/f'{start}.txt'
        index.write_text('\n'.join(files))
        command=['java','-Xmx512m','-Djava.awt.headless=true','-Dfile.encoding=UTF-8',
                 '-Djava.util.prefs.userRoot='+str(folder/f'prefs-{start}'),'--add-opens=java.base/java.lang=ALL-UNNAMED',
                 '-cp',os.pathsep.join(map(str,(classes,jar))),'OpenRocketReference','--batch',str(index)]
        with (folder/f'{start}.log').open('w') as log:
            subprocess.run(command,stdout=subprocess.DEVNULL,stderr=log,timeout=300,check=True)
        result=[read_reference(entry,folder/entry['id']) for entry in todo]
        print('checked',start,len(result),flush=True)
        return result
    with ThreadPoolExecutor(workers) as pool:
        results=[row for batch_rows in pool.map(batch,range(0,len(entries),12)) for row in batch_rows]
    if smoke:return
    data=dict(name=name,seed=SEEDS[name],rules_sha256=frozen,jar_sha256=sha,rows=results)
    data['sha256']=digest(data)
    write_json(dest,data)


def load(name):
    data=json.loads((DEST/(name+'_reference.json')).read_text())
    verify_fingerprint(data)
    entries=design(name)
    for entry,reference in zip(entries,data['rows'],strict=True):
        if not all(reference['checks'].values()) or digest(entry)!=reference['input_sha256']:
            raise ValueError('Mismatched reference input')
        entry['reference']=reference['reference']
    return entries


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('name',choices=list(SEEDS))
    for key in ('folder','jar','classes'):parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--workers',type=int,default=3)
    parser.add_argument('--smoke',action='store_true')
    generate(**vars(parser.parse_args()))

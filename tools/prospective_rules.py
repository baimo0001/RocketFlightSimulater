"""One-shot prospective design and OpenRocket reference generation.

No filtering based on simulation output. Freeze rules before constructing cases.
"""
import argparse
import copy
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from tools.rules_dataset import DATA, ROOT, digest, write_json


def design(rules):
    from rocket.project import validate_project
    from tools.validate_3d import wind_project
    from tools.validate_configuration_matrix import set_margin
    seeds=np.random.SeedSequence(20261217).spawn(30);rows=[]
    for i,seed in enumerate(seeds):
        rng=np.random.default_rng(seed);p=wind_project(2.,0.);b=p['body']
        b.update(diameter_m=float(rng.uniform(.035,.075)),nose_length_m=float(rng.uniform(.09,.29)),
                 nose_shape=('conical','ellipsoid','parabolic')[i%3],fin_count=3+i%2,
                 fin_root_m=float(rng.uniform(.10,.18)),fin_tip_m=float(rng.uniform(.03,.09)),
                 fin_span_m=float(rng.uniform(.04,.10)),fin_sweep_m=float(rng.uniform(.02,.09)))
        b['fin_position_m']=b['length_m']-b['fin_root_m']-.03
        factor=float(rng.uniform(.7,1.7))
        for part in b['parts']:part['mass_kg']*=factor
        p['motor']['propellant_mass_kg']*=float(rng.uniform(.6,2.))
        scale=float(rng.uniform(.7,5.))
        p['motor']['curve']=[[t,f*scale,*rest] for t,f,*rest in p['motor']['curve']]
        set_margin(p,float(rng.uniform(1.,2.5)))
        p['launch']['rail_length_m']=(0.,.4,.7,1.,2.,3.)[i%6]
        wind=0. if i%10==0 else float(rng.uniform(1.,12.))
        p['wind'].update(speed_m_s=wind,seed=int(seed.generate_state(1)[0]))
        p['attitude']['mode']='B'
        p['recovery'].update(area_m2=float(rng.uniform(.06,.2)),delay_s=float(rng.uniform(.3,.9)))
        p['solver'].update(rtol=1e-8,atol=1e-10,max_time_s=600.)
        mode='matched' if i%2==0 else 'geometry';b['drag_model']='constant' if mode=='matched' else 'geometry'
        identifier=f'prospective_{i+1:02d}';p['name']=identifier;validate_project(p)
        rows.append(dict(id=identifier,configuration=identifier,wind_m_s=wind,drag_mode=mode,
                         seed=p['wind']['seed'],project=p))
    result=dict(schema=1,kind='prospective_design',master_seed=20261217,rules_sha256=rules['sha256'],
                sampling='30 independent new geometry combinations; no result-based filtering; deterministic wind',rows=rows)
    result['sha256']=digest(result)
    return result


def reference(entry,jar,classes,java,output):
    from tools.validate_configuration_matrix import reference_properties
    from rocket.motor import build_motor
    from rocket.mass import MassModel
    p=entry['project'];directory=output/entry['id'];directory.mkdir(parents=True,exist_ok=True)
    (directory/'input.properties').write_text(reference_properties(p,entry['drag_mode']=='matched',entry['wind_m_s']))
    command=[java,'-Djava.awt.headless=true','-Dfile.encoding=UTF-8',
        '-Djava.util.prefs.userRoot='+str(directory/'preferences'),'--add-opens=java.base/java.lang=ALL-UNNAMED',
        '-cp',os.pathsep.join([str(classes),str(jar)]),'OpenRocketReference',str(directory/'input.properties'),str(directory)]
    result=subprocess.run(command,capture_output=True,text=True,timeout=300)
    (directory/'run.log').write_text(result.stdout+'\n'+result.stderr)
    if result.returncode:raise RuntimeError(entry['id']+': '+result.stderr[-1000:])
    with (directory/'summary.csv').open() as f:native={k:float(v) for k,v in next(csv.DictReader(f)).items()}
    motor=build_motor(p);mass=MassModel(p,motor).at(native['initial_time_s'])
    checks=dict(mass=abs(mass.mass_kg-native['initial_mass_kg'])<1e-7,
        cg=abs(mass.cg_m-native['initial_cg_m'])<1e-7,
        inertia=abs(mass.inertia_kg_m2/native['initial_inertia_kg_m2']-1)<1e-6,
        impulse=abs(motor.total_impulse_ns/native['total_impulse_ns']-1)<1e-6,
        effective_rail=abs(native['effective_rail_m']-p['launch']['rail_length_m'])<1e-9)
    if not all(checks.values()):raise ValueError(entry['id']+': input mismatch '+str(checks))
    print(entry['id']+' reference complete',flush=True)
    return {**entry,'reference':native,'matched_input_checks':checks}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=('design','reference'))
    parser.add_argument('--jar',type=Path);parser.add_argument('--classes',type=Path);parser.add_argument('--java',default='java')
    parser.add_argument('--output',type=Path,default=DATA/'reference_runs')
    args=parser.parse_args();rules=json.loads((DATA/'rules_v2.json').read_text());path=DATA/'prospective_design.json'
    if args.action=='design':
        manifest=design(rules)
        if path.exists() and json.loads(path.read_text())!=manifest:raise ValueError('Refusing to replace prospective design')
        if not path.exists():write_json(path,manifest)
        print(manifest['sha256']);return
    original=json.loads(path.read_text())
    if original['rules_sha256']!=rules['sha256']:raise ValueError('Rules changed after prospective design')
    target=DATA/'prospective_inputs.json'
    if target.exists():raise ValueError('Prospective references already generated; do not retune or overwrite')
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows=list(pool.map(lambda entry:reference(entry,args.jar,args.classes,args.java,args.output),original['rows']))
    result={**original,'kind':'prospective','design_sha256':original['sha256'],'rows':rows,
            'reference':'OpenRocket 23.09','jar_sha256':hashlib.sha256(args.jar.read_bytes()).hexdigest()}
    result.pop('sha256');result['sha256']=digest(result);write_json(target,result)


if __name__=='__main__':main()

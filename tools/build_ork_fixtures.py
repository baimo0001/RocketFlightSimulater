"""Generate saved-flight ORK fixtures using the installed OpenRocket 23.09 JAR.

The eight checked-in fixtures cover the MVP. --all converts all 15 matrix
configurations, including constructions which the MVP explicitly rejects.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

CASES = ('baseline','short_nose','long_nose','four_fins','long_rail','ellipsoid','parabolic','tail_contraction','tilted_rail')


def generate(args):
    from tools.validate_configuration_matrix import VARIANTS
    args.output.mkdir(parents=True,exist_ok=True)
    classes=args.output/'java-classes';classes.mkdir(exist_ok=True)
    source=Path(__file__).with_name('OpenRocketReference.java')
    subprocess.run([str(args.java),'-jar',str(args.compiler),'-17','-encoding','UTF8','-cp',str(args.jar),'-d',str(classes),str(source)],check=True)
    records=[]
    for case in (list(VARIANTS)+['tilted_rail'] if args.all else CASES):
        folder=args.projects/(('baseline' if case=='tilted_rail' else case)+'_wind_2_geometry')
        project=json.loads((folder/'project.json').read_text(encoding='utf-8'))
        props=(folder/'input.properties').read_text(encoding='utf-8')
        props+='\nsave_simulation_data=true\nnative_fixture=true\nmotor_name=NebulaFixture\nmanufacturer=Nebula\n'
        if case=='tilted_rail':
            props+='rail_angle_deg=5\nrail_direction_deg=30\n'
        target=args.output/case;target.mkdir(exist_ok=True)
        (target/'input.properties').write_text(props,encoding='utf-8')
        command=[str(args.java),'-Djava.awt.headless=true','-cp',str(args.jar)+__import__('os').pathsep+str(classes),'OpenRocketReference',str(target/'input.properties'),str(target)]
        with (target/'generation.log').open('w') as log:subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True)
        xml=(target/'reference.ork').read_bytes();filename=case+'.ork'
        # Keep one original pure-XML example and package the rest as standard ZIP.
        if case=='baseline':
            (args.output/filename).write_bytes(xml)
        else:
            with zipfile.ZipFile(args.output/filename,'w',compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr('rocket.ork',xml)
        motor=project['motor']
        eng=f"NebulaFixture {motor['diameter_m']*1000:g} {motor['length_m']*1000:g} P {motor['propellant_mass_kg']:.12g} {motor['dry_mass_kg']+motor['propellant_mass_kg']:.12g} Nebula\n"
        eng+=''.join(f'{r[0]:.12g} {r[1]:.12g}\n' for r in motor['curve'])
        (target/'NebulaFixture.eng').write_text('; Synthetic project thrust, MIT\n'+eng,encoding='utf-8')
        records.append(dict(case=case,file=filename,sha256=hashlib.sha256((args.output/filename).read_bytes()).hexdigest(),
                            motor_file=case+'/NebulaFixture.eng',supported=case not in ('two_lugs','tail_contraction','middle_contraction')))
        print(case,flush=True)
    manifest=dict(openrocket_version='23.09',jar_sha256=hashlib.sha256(args.jar.read_bytes()).hexdigest(),
                  fixtures=records,locale='zh_CN',simulation='native OpenRocket without custom physics listener')
    (args.output/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('java','jar','compiler','projects','output'):parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--all',action='store_true');generate(parser.parse_args())

"""Three constant-wind comparisons with the unmodified OpenRocket 23.09 engine."""
import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
from tools.validate_3d import wind_project
from verify_openrocket import make_properties
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.mass import MassModel


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--java',default='java');parser.add_argument('--javac',default='javac')
    parser.add_argument('--rail-length',type=float,default=1.)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    jar=args.install/'OpenRocket.jar';root=Path(__file__).resolve().parents[1]
    subprocess.run([args.javac,'--release','17','-encoding','UTF-8','-cp',str(jar),'-d',str(args.output),
                    str(root/'tools/OpenRocketReference.java')],check=True)
    rows=[]
    for speed in (2.,5.,8.):
        p=wind_project(2.,speed);p['launch']['rail_length_m']=args.rail_length;p['attitude']['mode']='B';motor=build_motor(p)
        flight=integrate_flight(p,motor,retain_samples=False)
        directory=args.output/f'wind_{speed:g}';directory.mkdir(exist_ok=True)
        text=make_properties(p,True)+f'\nspatial=true\nwind={speed}\nrecovery_area=.12\nrecovery_cd=1.2\nrecovery_delay=.5\n'
        mass=MassModel(p,motor)
        airframe=sum(part['mass_kg'] for part in p['body']['parts'])
        cg=sum(part['mass_kg']*part['position_m'] for part in p['body']['parts'])/airframe
        inertia=sum(part['mass_kg']*(part['length_m']**2/12+part['radius_m']**2/2+(part['position_m']-cg)**2) for part in p['body']['parts'])
        text+='\n'.join(f'{key}={value:.15g}' for key,value in dict(
            inertia_airframe=inertia,inertia_motor_x=p['motor']['position_m'],inertia_propellant_x=mass.fuel_x,
            inertia_propellant_intrinsic=mass.fuel_intrinsic).items())+'\n'
        (directory/'input.properties').write_text(text)
        result=subprocess.run([args.java,'-Djava.awt.headless=true','-Dfile.encoding=UTF-8',
            '-Djava.util.prefs.userRoot='+str(args.output/'preferences'),'--add-opens=java.base/java.lang=ALL-UNNAMED',
            '-cp',os.pathsep.join([str(args.output),str(jar)]),'OpenRocketReference',str(directory/'input.properties'),str(directory)],
            text=True,capture_output=True,timeout=120)
        (directory/'run.log').write_text(result.stdout+'\n'+result.stderr)
        if result.returncode:raise RuntimeError(result.stderr[-3000:])
        with (directory/'summary.csv').open() as stream:native={k:float(v) for k,v in next(csv.DictReader(stream)).items()}
        import math
        distance=math.hypot(flight['east_m'],flight['north_m'])
        row=dict(wind_m_s=speed,stability_cal=2.,rail_length_m=args.rail_length,app=flight['summary'],openrocket=native,
            app_east_m=flight['east_m'],app_north_m=flight['north_m'],app_distance_m=distance,
            apogee_relative_difference=abs(flight['summary']['apogee_m']/native['apogee_m']-1),
            flight_time_relative_difference=abs(flight['summary']['flight_time_s']/native['flight_time_s']-1),
            landing_distance_relative_difference=abs(distance/native['distance_m']-1))
        row['landing_target_pass']=row['landing_distance_relative_difference']<=.10
        row['matched_inputs']='constant axial Cd, thrust/mass/CG curve, transverse inertia, constant gravity, ENU wind, single instant chute'
        rows.append(row);print(json.dumps(row),flush=True)
    (args.output/'comparison.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
    if not all(row['landing_target_pass'] for row in rows):raise SystemExit(1)


if __name__=='__main__':main()
